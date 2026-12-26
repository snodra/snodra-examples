# example-d

The Python example service: a process on the Snodra library for Python, the PyPI distribution `snodra-messaging`
0.23.1 (the package `snodra`), with the Kafka event store (`snodra-messaging-kafka`), the MongoDB message store
(`snodra-messaging-mongo`) and the OpenTelemetry instrumentation (`snodra-messaging-observability`), and an HTTP API on
FastAPI and uvicorn. It serves the HTTP API of [contracts/http.md](../contracts/http.md) and the message types of
[contracts/messages.md](../contracts/messages.md), like the other example services, connected to both hubs of the
sandbox. Python 3.13, managed with [uv](https://docs.astral.sh/uv/); the dependencies are the released packages from
PyPI, pinned in `uv.lock`.

## What it owns

- **The coin toy**: the command `examples.FlipCoin` (replies `heads` when `len(caller)` is even, else `tails`, and
  publishes `examples.CoinFlipped`) and the query `examples.CountFlips`.
- **The shipments of the order story** (`shipping`): the commands `shipping.CreateShipment`,
  `shipping.CancelShipment` and `shipping.MarkDelivered`, the queries `shipping.GetShipment`, `shipping.ListShipments`
  (streaming) and `shipping.WatchShipment` (subscription), and their endpoints under `/shipments`. A shipment is
  `ship-<orderId>` unless the request names one.
- **The shipment saga `shipping.Shipment`**: it takes each shipment to the partner, `fake-partner` as carrier, and
  publishes `shipping.ShipmentDispatched` once the label is ready — then it waits for the order's invoice:
  `billing.InvoiceIssued` schedules `shipping.MarkDelivered` 3 seconds later, and no invoice within 15 s
  (`INVOICE_DEADLINE`) cancels the shipment `NOT_INVOICED`. No label within 30 s: `TIMEOUT`; a submit whose outcome is
  unknown: `UNKNOWN_OUTCOME`. See [The carrier's answer](#the-carriers-answer).
- **Its share of what every service does**: the five shared queries (`examples.Inventory` answers a count of 9;
  `examples.OrderFacts` answers the status of the order's shipment and the shipping events it published for it), the
  six toy events and the nineteen story events in its `default` processor (`payments.PaymentCaptured` and
  `orders.OrderCancelled` also set the flags `paid` and `orderCancelled` of the order's shipments), the audit notes in
  its `audit` processor and their dead letters.
- **Its ring neighbour is `example-e`**, which it sends `examples.CheckPalindrome` and `examples.CountPalindromes` to:
  `/ring/command` and `/ring/query` send them by wire name. While no `example-e` runs they answer the hub's
  `NO_HANDLER` (503).
- **Its own traffic**: the built-in schedule sends, every 30 s to 1 min, a round of the requests its HTTP endpoints send
  (a shipment to create and its query, the toy, the ring, the shared queries and the order facts, a counter
  subscription, an audit note), so an undriven sandbox shows traffic on the hubs' dashboards. In the sandbox every
  command and query crosses a hub, those to `example-d` itself too: the shipment, its query, the toy and the shipment
  saga's commands as well as the ring, the shared queries, the order facts and the subscription (`infra/compose.yaml`
  sets the library's `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` from `EXAMPLES_THROUGH_HUB`). With the library's default,
  off, a command, or a query that is not shared, of a type `example-d` handles is answered inside it, without a hub.
  `GET /schedule` shows its last round ([contracts/http.md](../contracts/http.md#get-schedule)).

Its state is in memory (the flip counts, the counters, the events seen, the audit lists, the shipments and the order
facts) except what the library keeps in its MongoDB database `example-d` (the outbox, the processed events, the dead
letters, the processor control, the sagas, their deadlines and the external calls); the store prepares its collections
and indexes at startup. The shipments are per instance: with several instances of `example-d`, a shipment may sit on
another instance than the one you ask, so ask each, or all of them with `GET /scatter/order-facts?orderId=<id>`. In the
sandbox the shipping commands, which carry the order id (or the shipment id) as routing key, reach the same instance
for one key through either hub; `GET /shipments/{shipmentId}` sends `shipping.GetShipment`, a query the hub sends to
any instance, so under `make scale` it may answer 404 for a shipment another instance holds.

## The carrier's answer

The shipment saga starts on `shipping.ShipmentCreated`, which `shipping.CreateShipment` publishes. It sends
`shipping.RequestLabel` to this service's own idempotent handler, which posts the job
`{jobId: <shipmentId>, name: <customer>, replyWebhook: <this service's>, replyTopic: <this service's>}` to
`fake-partner` with the command's `idempotency-key` as its `Idempotency-Key`: the partner answers on the webhook or the
reply topic by the customer's prefix. A `webhook-` or unprefixed customer is answered after 1 second on
`POST /partner/webhook`; a `topic-` customer on the reply topic `partner.example-d.events`; the handler and the
external source `partner` apply each delivery once by its `deliveryId`, and either way it becomes
`shipping.LabelReady`, keyed by the shipment.

A `poll-` customer's job is polled instead: from the saga's start, every 2 seconds, it sends `shipping.PollCarrier` with
the attempt number, and that handler (idempotent by `jobId` and `attempt`) calls `GET /jobs/{jobId}` once and, when the
job reads `DONE`, publishes `shipping.LabelReady`. The saga then stops polling and dispatches the shipment
(`shipping.ShipmentDispatched`). A carrier that answers slowly (`poll-`, 5 s) is found by a later poll; one that
never answers (`silent-`) leaves the shipment to the saga's 30-second deadline (`TIMEOUT`).

Once dispatched, the shipment waits for the order's invoice: `example-e` publishes `billing.InvoiceIssued` (keyed
`orderId`) when the invoicing authority has answered, and the saga — associated with the order since its start —
schedules `shipping.MarkDelivered` 3 seconds later (`DELIVERY_TIME`), cancelling its `invoice-timeout` deadline. An
invoice that arrives before the label is ready is remembered: the dispatch then schedules the delivery at once. No
invoice within 15 s (`INVOICE_DEADLINE`) and the shipment is cancelled with `NOT_INVOICED`
(`shipping.ShipmentCancelled`, keyed `orderId`): the shipment only — `example-a`'s `orders.Fulfilment`, on the
shipment's own cancellation, cancels the order (`SHIPMENT_CANCELLED`, detail `NOT_INVOICED`) and compensates. A
shipment delivered or cancelled meanwhile ends without publishing anything.

The partner's errors are classified by the handlers, and the saga relay acts on them: a connection never made, a 5xx
or a 429 are retryable (the relay sends the command again later, under the same key); a connection that broke after
the job went out (a `crash-` job) is an unknown outcome, which the saga hears as `UNKNOWN_OUTCOME` and cancels the
shipment with; another 4xx is a permanent failure (`FAILED`). A poll that fails is always retryable, and a job the
partner does not know (404) is simply not done yet. A poll sent before the label was ready and given up after the
dispatch changes nothing: the shipment's outcome is known. Each call to the partner has a connection of its own, 3
seconds to connect and 5 to read.

The saga sets the outcome in this instance's memory before it records the event, so a command that follows the event
never meets the old status. A shipment cancelled on request (`POST /shipments/{id}/cancel`) or delivered is never
overwritten: the saga ends on the shipment's `shipping.ShipmentCancelled`, and an answer that still arrives publishes
nothing. The library may run an event and a deadline of one saga side by side and keeps the one that commits first:
an outcome that meets another outcome of the same saga, not yet committed, fails its handling. The library attempts
an event's handling twice in quick succession (a deadline's is left for its next claim) and by then finds the saga as
the winner left it; an event's handling that loses both attempts is parked as a saga failure, and nothing is published
for it.

A shipments command whose event cannot be published takes its change back and fails with the library's retryable
marker (`snodra.Retryable`): the saga's relay that sent it (the fulfilment saga's, or the shipment saga's for
`shipping.MarkDelivered`) sends it again, and a caller over HTTP gets a 502 `HANDLER_ERROR` and may send it again.

## Dead letters

The Python library keeps the letters in MongoDB and administers them in this instance (`app.dead_letters`): the same
code the hub's processor control runs. `/audit/dead-letters/**` call it directly, so they need no hub, no write token
and no HTTP round trip. The answers are the contract's: a retry is always a 200 with its result, a discard of an
unknown letter a 404 `NOT_FOUND`, and a processor other than `default` and `audit` a 400. A `limit` larger than 100
returns the whole list; nothing is cut per processor.

## Feature → file

The sources are in `src/example_d/`, the tests in `tests/`.

| Feature | File |
|---|---|
| Main: the stores, the registrations, the HTTP server, the shutdown | `__main__.py` |
| Settings (`EXAMPLES_NEIGHBOUR`, `SNODRA_STORE_MONGO_*`, `PARTNER_URL`, `PARTNER_WEBHOOK_SECRET`, `PARTNER_REPLY_WEBHOOK`, `PARTNER_TOPIC`, the host name) | `settings.py` |
| The message types, with the shared schemas as overrides (`message_type(..., schema=, response_schema=)`) | `messages.py` |
| The shared schemas: `schemas/`, byte-for-byte copies of `contracts/schemas/`, and `shared_type` | `schemas.py` |
| The toy: `FlipCoin`, `CountFlips` (`@app.command_handler`, `@app.query_handler`, `app.publish`) | `coin.py` |
| The shared queries: `Inventory`, `Rows`, `WatchCounter`, `OpenSubscriptions`, and their callers (`gather`, `stream`, `subscribe`; the scatter-gather, list and watch the story uses too) | `shared.py` |
| The ring: the toy of every service, the others sent by wire name (example-d's own by its dataclasses); `/ring/*`, `/toy/*` | `ring.py` |
| The story's message types: the shipments, the saga's private types, the nineteen story events, `examples.OrderFacts` | `story_messages.py` |
| The shipments: the commands, the queries, the watch; `/shipments/**` | `shipments.py` |
| The shipment saga `shipping.Shipment` (`@app.saga`, `saga_start`, `saga_event`, `saga_deadline`, `saga_command_failed`) | `shipment_saga.py` |
| The partner as carrier: `POST /jobs`, `GET /jobs/{jobId}`, the two idempotent handlers (`@app.idempotent_command_handler`), the webhook and the reply topic's translator | `partner.py` |
| `examples.OrderFacts` and `/scatter/order-facts` | `facts.py` |
| The toy and story events seen by the `default` processor (`@app.event_handler`), and the flags they set; `/events/seen` | `events.py` |
| The `audit` processor, its replay-free notifier and its resets; `/audit/notes`, `/failing`, `/handled`, `/notified`, `/resets` | `audit.py` |
| The dead letters through the library's administration; `/audit/dead-letters/**` | `deadletters.py` |
| The built-in schedule and `GET /schedule` | `schedule.py` |
| HTTP: the FastAPI app, `/info`, the partner's webhook route, the parameters, the error answers | `http.py` |
| Metrics over OTLP | `telemetry.py` |
| Image (built with the repository root as context; refuses copies of the schemas that drifted) | `Dockerfile` |

## Running it alone

In the sandbox, with only what it needs (the hubs, Kafka, MongoDB, Grafana, and `fake-partner` for the shipments),
from the repository root:

```sh
infra/scripts/dev-hub-pki.sh
docker compose -p snodra-examples -f infra/compose.yaml up -d --build --wait example-d fake-partner
curl -s localhost:8094/info
curl -s -X POST localhost:8094/toy/command -H 'content-type: application/json' -d '{"value":"ada"}'
curl -s 'localhost:8094/toy/query?value=ada'
curl -s -X POST localhost:8094/shipments -H 'content-type: application/json' \
  -d '{"orderId":"ord-1","customer":"ada","sku":"mug","quantity":1}'
curl -s localhost:8094/shipments/ship-ord-1     # DISPATCHED about 2 seconds later; DELIVERED 3 seconds after the order's invoice is issued (POST /invoices on example-e), or CANCELLED NOT_INVOICED 15 seconds after the dispatch
make down
```

On the host, with uv, against hubs, Kafka and MongoDB of your own:

```sh
cd example-d
uv sync
SNODRA_SERVER_ADDRESS=localhost:7002,localhost:7012 \
SNODRA_KAFKA_BOOTSTRAP_SERVERS=localhost:9092 \
SNODRA_STORE_MONGO_URI='mongodb://localhost:27017/?replicaSet=rs0' \
PARTNER_URL=http://localhost:8095 \
PARTNER_WEBHOOK_SECRET=dev-only-partner-webhook-secret \
PARTNER_REPLY_WEBHOOK=http://localhost:8094/partner/webhook \
PARTNER_TOPIC=partner.example-d.events \
uv run python -m example_d
```

| Variable | Default | Meaning |
|---|---|---|
| `SNODRA_SERVICE_NAME` | `example-d` | the service's name |
| `SERVER_PORT` | `8094` | the HTTP port (`8080` in the image) |
| `SNODRA_SERVER_ADDRESS` | `static://snodra-server:7000` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP_SERVERS` | `kafka:19092` | Kafka, the event store |
| `SNODRA_STORE_MONGO_URI` | `mongodb://localhost:27017/?replicaSet=rs0` | MongoDB, the message store (a replica set) |
| `SNODRA_STORE_MONGO_DATABASE` | `example-d` | the service's database |
| `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` | `false` (`true` in the sandbox, from `EXAMPLES_THROUGH_HUB`) | the library's setting: `true` sends every `send` and `query` through a hub, its own types' too; `false` answers a command, or a query that is not shared, of its own type in-process |
| `EXAMPLES_NEIGHBOUR` | `example-e` | the ring neighbour, one of the other four services in the five-service ring |
| `EXAMPLES_SCHEDULE`, `EXAMPLES_SCHEDULE_MIN`, `EXAMPLES_SCHEDULE_MAX` | `on`, `30s`, `60s` | the built-in schedule: a round of its own traffic every 30 s to 1 min ([contracts/http.md](../contracts/http.md#get-schedule)) |
| `PARTNER_URL` | `http://localhost:8095` | where `fake-partner`, the carrier, is (`http://fake-partner:8080` in the sandbox) |
| `PARTNER_WEBHOOK_SECRET` | `dev-only-partner-webhook-secret` | the shared webhook secret (a dev-only value, not a secret) |
| `PARTNER_REPLY_WEBHOOK` | `http://localhost:8094/partner/webhook` | this service's webhook, sent with every job |
| `PARTNER_TOPIC` | `partner.example-d.events` | this service's reply topic, sent with every job |
| `SNODRA_OTLP_ENDPOINT`, `OTEL_METRIC_EXPORT_INTERVAL` | unset (no metrics), `60000` | metrics over OTLP/gRPC, every that many milliseconds |

The library's other settings (`SNODRA_*`) are those of its configuration page.

## Tests

`uv run pytest` (no Docker): the toy on the library's in-memory stores (the reply, the count, the event in the outbox),
the shipments (each command's rule, the outcome a saga sets, the facts, the watch's updates, a failed publish taken
back, the request bodies), the shipment saga on an app started on the in-memory stores against a fake carrier
(dispatched then delivered once the invoice is issued, cancelled meanwhile, unknown outcome, a webhook name not
polled, no invoice within the deadline), the partner client's
error classes, the webhook's signature checks and its one-application-per-delivery, the partner topic's translator, the
order facts,
the story events and their flags, the shared queries' handlers, the audit handler and its resets, the dead-letter views and outcomes against a fake library, the ring's by-name messages, the events seen, the error answers and parameters, the settings
and the schedule's, and the schema overrides against `contracts/schemas/`. `uv run ruff check` and
`uv run ruff format --check` keep it tidy. The behaviour shared with the other services, the schedule's rounds
included, is tested over HTTP by the suite in [tests/](../tests/).
