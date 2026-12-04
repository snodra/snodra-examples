# example-c

The Go example service: a binary on the Snodra library for Go, the module `github.com/snodra/snodra-messaging-go`
v0.22.0, with the Kafka event store (`.../kafka`), the SQL message store on PostgreSQL (`.../sql`) and the
OpenTelemetry instrumentation (`.../observability`), and an HTTP API on the standard library's `net/http`. It serves
the HTTP API of [contracts/http.md](../contracts/http.md) and the message types of
[contracts/messages.md](../contracts/messages.md), like the other example services, connected to both hubs of the
sandbox.

## What it owns

- **The dice toy**: the command `examples.RollDice` (replies `len(player) % 6 + 1`, publishes `examples.DiceRolled`)
  and the query `examples.CountRolls`.
- **The payments of the order story** (`payments`): the commands `payments.AuthorizePayment`,
  `payments.CapturePayment` and `payments.RefundPayment`, the queries `payments.GetPayment`, `payments.ListPayments`
  (streaming) and `payments.WatchPayment` (subscription), and their endpoints under `/payments`. A payment is
  `pay-<orderId>` unless the request names one; a `nocapture-` customer's capture is refused (502 `HANDLER_ERROR`).
- **The payment saga `payments.Payment`**: it takes each payment to the partner, `fake-partner` as payment gateway,
  and publishes `payments.PaymentAuthorized` or `payments.PaymentDeclined` (a `declined-` customer: `DECLINED`; no
  answer within 30 s: `TIMEOUT`; a submit whose outcome is unknown: `UNKNOWN_OUTCOME`). See
  [The gateway's answer](#the-gateways-answer).
- **Its share of what every service does**: the five shared queries (`examples.Inventory` answers a count of 5;
  `examples.OrderFacts` answers the status of the order's payment and the payment events it published for it), the
  five toy events and the sixteen story events in its `default` processor (`orders.OrderCancelled` and
  `shipping.ShipmentDelivered` also set the flags `orderCancelled` and `settled` of the order's payments), the audit
  notes in its `audit` processor and their dead letters.
- **Its ring neighbour is `example-d`**: `/ring/command` and `/ring/query` send `examples.FlipCoin` and
  `examples.CountFlips` to it by wire name. While no `example-d` runs they answer the hub's `NO_HANDLER` (503).
- **Its own traffic**: the built-in schedule sends, every 30 s to 1 min, a round of the requests its HTTP endpoints send
  (a payment to authorize and its query, the toy, the ring, the shared queries and the order facts, a counter
  subscription, an audit note), so an undriven sandbox shows traffic on the hubs' dashboards. In the sandbox every
  command and query crosses a hub, those to `example-c` itself too: the payment, its query, the toy and the payment
  saga's commands as well as the ring, the shared queries, the order facts and the subscription (`infra/compose.yaml`
  sets the library's `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` from `EXAMPLES_THROUGH_HUB`). With the library's default,
  off, a command, or a query that is not shared, of a type `example-c` handles is answered inside it, without a hub.
  `GET /schedule` shows its last round ([contracts/http.md](../contracts/http.md#get-schedule)).

Its state is in memory (the roll counts, the counters, the events seen, the audit lists, the payments and the order
facts) except what the library keeps in its PostgreSQL database `example_c` (the outbox, the processed events, the dead
letters, the processor control, the sagas, their deadlines and the external calls); the store applies its schema at
startup. The payments are per instance: with several instances of `example-c`, a payment may sit on another instance
than the one you ask, so ask each, or all of them with `GET /scatter/order-facts?orderId=<id>`. In the sandbox the
payments commands, which carry the order id (or the payment id) as routing key, reach the same instance for one key
through either hub; `GET /payments/{paymentId}`, and the `payments.GetPayment` that `…/capture` and `…/refund` ask
first, is a query the hub sends to any instance, so under `make scale` it may answer 404 for a payment another
instance holds.

A payments command whose event cannot be published takes its change back and fails with the library's retryable
marker (`snodra.Retryable`): the fulfilment saga's relay sends it again, and a caller over HTTP gets a 502
`HANDLER_ERROR` and may send it again.

## The gateway's answer

The payment saga starts on `payments.PaymentRequested`, which `payments.AuthorizePayment` publishes. It sends
`payments.SubmitToGateway` to this service's own idempotent handler, which posts the job
`{jobId: <paymentId>, name: <customer>, replyWebhook: <this service's>, replyTopic: <this service's>}` to
`fake-partner` with the command's `idempotency-key` as its `Idempotency-Key`: the partner answers on the webhook or the
reply topic by the customer's prefix. A `webhook-` or unprefixed customer is answered after 1 second on
`POST /partner/webhook`; a `topic-` customer on the reply topic `partner.example-c.events`; the handler and the
external source `partner` apply each delivery once by its `deliveryId`, and either way it becomes
`payments.GatewayAnswered`, keyed by the payment.

A `poll-` customer's job is polled instead: from the saga's start, every 2 seconds, it sends `payments.PollGateway` with
the attempt number, and that handler (idempotent by `jobId` and `attempt`) calls `GET /jobs/{jobId}` once and, when the
job reads `DONE`, publishes `payments.GatewayAnswered`. The saga then authorizes the payment, or declines it for a
`declined-` customer, and ends, which stops the polls. A gateway that answers slowly (`poll-`, 5 s) is found by a later
poll; one that never answers (`silent-`) leaves the payment to the saga's 30-second deadline (`TIMEOUT`).

The partner's errors are classified by the handlers, and the saga relay acts on them: a connection never made, a 5xx
or a 429 are retryable (the relay sends the command again later, under the same key); a connection that broke after
the job went out (a `crash-` job) is an unknown outcome, which the saga hears as `UNKNOWN_OUTCOME` and declines the
payment with; another 4xx is a permanent failure (`FAILED`). A poll that fails is always retryable, and a job the
partner does not know (404) is simply not done yet.

The saga sets the outcome in this instance's memory before it records the event, so a command that follows the event
never meets the old status. A payment refunded meanwhile is never overwritten: the saga ends and publishes nothing.
Two outcomes of one saga can race (the gateway's answer at the 30-second deadline, say): the handling that finds the
other outcome already set fails. The library attempts an event's handling twice in quick succession (a deadline's is
left for its next claim) and by then finds the saga as the winner left it; an event's handling that loses both
attempts is parked as a saga failure, and nothing is published for it. So a payment's status, its facts and its
events always agree.

## Dead letters go through the hub

The Go library parks the letters in the message store and works them only through the hub's processor control: it
answers the hub's list, retry, retry-all and discard actions, and has no local administration API. So
`/audit/dead-letters/**` call the hubs' HTTP API
(`/api/v1/services/example-c/processors/<processor>/dead-letters...`, see the hub's *Processor control* page) with the
hubs' write token, which `infra/scripts/dev-hub-pki.sh` writes to `infra/.secrets/hub-control/` and compose mounts
read-only into the container. The token is read at every call; the hubs in `HUB_HTTP_URL` are tried in order until
one answers. The answers are the contract's whatever the hub's shape: a retry is always a 200 with its result
(the hub's 404 and 409 included), a discard of an unknown letter a 404 `NOT_FOUND`, and a processor other than
`default` and `audit` a 400. The hub lists at most 100 letters of a processor at a time, so a larger `limit` returns
at most 100 per processor. Without the token the hubs refuse the writes, and the service answers `PERMISSION_DENIED`
(403).

## Feature → file

All sources are in this directory, each with its `_test.go`.

| Feature | File |
|---|---|
| Main: the stores, the registrations, the HTTP server, the health check, the shutdown | `main.go` |
| Settings (`EXAMPLES_NEIGHBOUR`, `SNODRA_STORE_SQL_URL`, `HUB_HTTP_URL`, `HUB_WRITE_TOKEN_FILE`, `PARTNER_URL`, `PARTNER_WEBHOOK_SECRET`, `PARTNER_REPLY_WEBHOOK`, `PARTNER_TOPIC`, the host name) | `settings.go` |
| The message types, with the shared schemas as overrides (`JSONSchema()`, `ResponseJSONSchema()`) | `messages.go` |
| The shared schemas: `//go:embed` of `schemas/`, byte-for-byte copies of `contracts/schemas/` | `schemas.go` |
| The toy: `RollDice`, `CountRolls` | `dice.go` |
| The shared queries: `Inventory`, `Rows`, `WatchCounter`, `OpenSubscriptions`, and their callers (the scatter-gather and the watch the story uses too) | `shared.go` |
| The ring: the toy of every service, the neighbour's sent by wire name; `/ring/*`, `/toy/*` | `ring.go` |
| The story's message types: the payments, the saga's private types, the sixteen story events, `examples.OrderFacts` | `story_messages.go` |
| The payments: the commands, the queries, the watch; `/payments/**` | `payments.go` |
| The payment saga `payments.Payment` | `payment_saga.go` |
| The partner as payment gateway: `POST /jobs`, `GET /jobs/{jobId}`, the two idempotent handlers, the webhook `POST /partner/webhook` and the reply topic | `partner.go` |
| `examples.OrderFacts` and `/scatter/order-facts` | `facts.go` |
| The toy and story events seen by the `default` processor, and the flags they set; `/events/seen` | `events.go` |
| The `audit` processor, its replay-free notifier and its resets; `/audit/notes`, `/failing`, `/handled`, `/notified`, `/resets` | `audit.go` |
| The dead letters through the hubs' HTTP API; `/audit/dead-letters/**` | `deadletters.go` |
| The built-in schedule and `GET /schedule` | `schedule.go` |
| HTTP: the router, `/info`, the partner's webhook route, the parameters, the error answers | `http.go` |
| Metrics over OTLP | `telemetry.go` |
| Image (built with the repository root as context; refuses copies of the schemas that drifted) | `Dockerfile` |

## Running it alone

In the sandbox, with only what it needs (the hubs, Kafka, PostgreSQL, Grafana, and `fake-partner` for the payments),
from the repository root:

```sh
infra/scripts/dev-hub-pki.sh
docker compose -p snodra-examples -f infra/compose.yaml up -d --build --wait example-c fake-partner
curl -s localhost:8093/info
curl -s -X POST localhost:8093/toy/command -H 'content-type: application/json' -d '{"value":"ada"}'
curl -s 'localhost:8093/toy/query?value=ada'
curl -s -X POST localhost:8093/payments -H 'content-type: application/json' \
  -d '{"orderId":"ord-1","customer":"ada","amount":20}'
curl -s localhost:8093/payments/pay-ord-1        # AUTHORIZED about 2 seconds later
make down
```

On the host, with Go 1.27, against hubs, Kafka and PostgreSQL of your own:

```sh
cd example-c
SNODRA_SERVER_ADDRESS=localhost:7002,localhost:7012 \
SNODRA_KAFKA_BOOTSTRAP=localhost:9092 \
SNODRA_STORE_SQL_URL=postgres://examples:examples@localhost:5432/example_c \
HUB_HTTP_URL=http://localhost:7001,http://localhost:7011 \
HUB_WRITE_TOKEN_FILE=../infra/.secrets/hub-control/dashboard-write.token \
PARTNER_URL=http://localhost:8095 \
PARTNER_WEBHOOK_SECRET=dev-only-partner-webhook-secret \
PARTNER_REPLY_WEBHOOK=http://localhost:8093/partner/webhook \
PARTNER_TOPIC=partner.example-c.events \
go run .
```

| Variable | Default | Meaning |
|---|---|---|
| `SNODRA_SERVICE_NAME` | `example-c` | the service's name |
| `SERVER_PORT` | `8093` | the HTTP port (`8080` in the image) |
| `SNODRA_SERVER_ADDRESS` | `static://snodra-server:7000` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP` | `kafka:19092` | Kafka, the event store |
| `SNODRA_STORE_SQL_URL` | `postgres://examples:examples@localhost:5432/example_c` | PostgreSQL, the message store |
| `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` | `false` (`true` in the sandbox, from `EXAMPLES_THROUGH_HUB`) | the library's setting: `true` sends every `Send` and `Query` through a hub, its own types' too; `false` answers a command, or a query that is not shared, of its own type in-process |
| `EXAMPLES_NEIGHBOUR` | `example-d` | the ring neighbour |
| `EXAMPLES_SCHEDULE`, `EXAMPLES_SCHEDULE_MIN`, `EXAMPLES_SCHEDULE_MAX` | `on`, `30s`, `60s` | the built-in schedule: a round of its own traffic every 30 s to 1 min ([contracts/http.md](../contracts/http.md#get-schedule)) |
| `HUB_HTTP_URL` | `http://localhost:7001` | the hubs' HTTP API, comma-separated: the dead-letter administration |
| `HUB_WRITE_TOKEN_FILE` | none | the file holding the hubs' write token |
| `PARTNER_URL` | `http://localhost:8095` | where `fake-partner`, the payment gateway, is (`http://fake-partner:8080` in the sandbox) |
| `PARTNER_WEBHOOK_SECRET` | `dev-only-partner-webhook-secret` | the shared webhook secret (a dev-only value, not a secret) |
| `PARTNER_REPLY_WEBHOOK` | `http://localhost:8093/partner/webhook` | this service's webhook, sent with every job |
| `PARTNER_TOPIC` | `partner.example-c.events` | this service's reply topic, sent with every job |
| `SNODRA_OTLP_ENDPOINT`, `OTEL_METRIC_EXPORT_INTERVAL` | unset (no metrics), `60000` | metrics over OTLP/gRPC, every that many milliseconds |

The library's other settings (`SNODRA_*`) are those of its configuration page; the SQL store adds
`SNODRA_STORE_SQL_NOTIFY` and `SNODRA_STORE_SQL_PURGE_INTERVAL_MS`.

## Tests

`go test -race ./...` (no Docker): the toy on the library's in-memory stores (the reply, the count, the event in the
outbox), the payments (each command's rule, the facts, the watch's updates, the request bodies), the payment saga on
an app started on the in-memory stores against a fake gateway (`httptest`: authorized, declined, refunded meanwhile,
unknown outcome, a webhook answer without a poll), the partner client's error classes, the webhook's signature checks,
its at/over-limit bodies and its one-application-per-delivery, the partner topic's translator, the saga's
poll-only-for-`poll-` scheduling, the order facts, the shared queries' handlers, the audit
handler and its resets, the dead-letter calls against a fake hub, the ring's by-name messages, the events seen, the
error answers and parameters, the settings and the schedule's, and the schema overrides against `contracts/schemas/`.
`go vet ./...` and `gofmt -l .` keep it tidy. The behaviour shared with the other services, the schedule's rounds
included, is tested over HTTP by the suite in [tests/](../tests/).
