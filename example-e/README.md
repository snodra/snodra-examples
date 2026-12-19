# example-e

The TypeScript example service: a process on the Snodra library for TypeScript, the npm package `snodra-messaging`
0.5.0, with the Kafka event store (`snodra-messaging-kafka`), the SQL message store on MySQL (`snodra-messaging-sql`,
`mysql2` its dependency) and the OpenTelemetry instrumentation (`snodra-messaging-observability`), and an HTTP API on
`node:http` (no web framework). It serves the HTTP API of [contracts/http.md](../contracts/http.md) and the message
types of [contracts/messages.md](../contracts/messages.md), like the other example services, connected to both hubs of
the sandbox. Node 24, TypeScript ESM compiled with `tsc`; the dependencies are the released packages from npm, pinned
in `package-lock.json`. In its image it runs as `node dist/main.js` from `node:24-bookworm-slim` (the Kafka client is
a native module built for glibc).

## What it owns

- **The palindrome toy**: the command `examples.CheckPalindrome` (replies whether `word` reads the same reversed, in
  Unicode code points, and publishes `examples.PalindromeChecked`) and the query `examples.CountPalindromes`.
- **The invoices of the order story** (`billing`): the commands `billing.IssueInvoice` (it asks `orders.GetOrder` of
  `example-a` and `payments.GetPayment` of `example-c` before it creates anything; an invoice already known changes
  nothing), `billing.VoidInvoice` and `billing.CreditInvoice`, the queries `billing.GetInvoice`,
  `billing.ListInvoices` (streaming) and `billing.WatchInvoice` (subscription), the events
  `billing.InvoiceIssued`, `billing.InvoiceVoided` and `billing.CreditNoteIssued`, and the endpoints under `/invoices`.
  An invoice is `inv-<orderId>` unless the request names one; its number, once issued, is `INV-<orderId>` and its
  credit note `cn-<orderId>`. A `noinvoice-` customer's invoice is never submitted to the partner: it stays `PENDING`
  until it is voided.
- **The invoicing saga `billing.Invoicing`**: it takes each requested invoice to the partner, `fake-partner` as the
  invoicing/tax authority, and publishes `billing.InvoiceIssued` once the authority answers on
  `POST /partner/webhook`, on the reply topic `partner.example-e.events` or by the poll (`billing.InvoiceReady`);
  the 30 s deadline and a failed command fail it (`billing.InvoiceFailed`), and a voided invoice ends it so a late
  answer issues nothing. See [The authority's answer](#the-authoritys-answer).
- **Its share of what every service does**: the five shared queries (`examples.Inventory` answers a count of 4;
  `examples.OrderFacts` answers the status of the order's invoice and the billing events it published for it), the six
  toy events and the nineteen story events in its `default` processor (a captured payment issues the order's
  invoice, a cancelled order voids it, a refunded payment credits an `ISSUED` one or voids a `PENDING` one), the
  audit notes in its `audit` processor and their dead letters.
- **Its ring neighbour is `example-a`**, which closes the ring: `/ring/command` and `/ring/query` send
  `examples.SendGreeting` and `examples.CountGreetings` to it by wire name. While no `example-a` runs they answer the
  hub's `NO_HANDLER` (503).
- **Its own traffic**: the built-in schedule sends, every 30 s to 1 min, a round of the requests its HTTP endpoints
  send (an invoice to issue and its query, the toy, the ring, the shared queries and the order facts, a counter
  subscription, an audit note), so an undriven sandbox shows traffic on the hubs' dashboards. In the sandbox every
  command and query crosses a hub, those to `example-e` itself too: the invoice, its query, the toy and the invoicing
  saga's commands as well as the ring, the shared queries, the order facts and the subscription
  (`infra/compose.yaml` sets the library's `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` from `EXAMPLES_THROUGH_HUB`). With
  the library's default, off, a command, or a query that is not shared, of a type `example-e` handles is answered
  inside it, without a hub. `GET /schedule` shows its last round
  ([contracts/http.md](../contracts/http.md#get-schedule)).

Its state is in memory (the palindrome counts, the counters, the events seen, the audit lists, the invoices and the
order facts) except what the library keeps in its MySQL database `example_e` (the outbox, the processed events, the
dead letters, the processor control, the sagas, their deadlines and the external calls); the store applies its frozen
schema at startup. The invoices are per instance: with several instances of `example-e`, an invoice may sit on another
instance than the one you ask, so ask each, or all of them with `GET /scatter/order-facts?orderId=<id>`. In the
sandbox the billing commands, which carry the order id (or the invoice id) as routing key, reach the same instance for
one key through either hub; `GET /invoices/{invoiceId}` sends `billing.GetInvoice`, a query the hub sends to any
instance, so under `make scale` it may answer 404 for an invoice another instance holds.

## The authority's answer

The invoicing saga starts on `billing.InvoiceRequested`, which the `billing.IssueInvoice` handler publishes once the
invoice is stored `PENDING`. The saga sends `billing.SubmitInvoice` to this service's own idempotent handler, which
posts the job `{jobId: <invoiceId>, name: <customer>, replyWebhook: <this service's>, replyTopic: <this service's>}` to
`fake-partner` with the command's `idempotency-key` as its `Idempotency-Key`: the partner answers on the webhook or the
reply topic by the customer's prefix. A `webhook-` or unprefixed customer is answered after 1 second on
`POST /partner/webhook`; a `topic-` customer on the reply topic `partner.example-e.events`; the handler and the
external source `partner` apply each delivery once by its `deliveryId`, and either way it becomes
`billing.InvoiceReady`, keyed by the invoice.

A `poll-` customer's job is polled instead: from the saga's start, every 2 seconds, it sends `billing.PollInvoice`
with the attempt number, and that handler (idempotent by `jobId` and `attempt`) calls `GET /jobs/{jobId}` once and,
when the job reads `DONE`, publishes `billing.InvoiceReady`. The saga then cancels its deadline and polling, sets the
invoice `ISSUED` with its number and publishes `billing.InvoiceIssued` (keyed by the order), and ends.

The partner's errors are classified by the handlers, and the saga relay acts on them: a connection never made, a 5xx
or a 429 are retryable (the relay sends the command again later, under the same key); a connection that broke after
the job went out (a `crash-` job) is an unknown outcome, which the saga hears as `UNKNOWN_OUTCOME` and fails the
invoice with; another 4xx is a permanent failure (`FAILED`). A poll that fails is always retryable, and a job the
partner does not know (404) is simply not done yet. Each call to the partner has a connection of its own, 3 seconds
to connect and 5 to read. At the 30-second deadline a still `PENDING` invoice becomes `FAILED` with the reason
`TIMEOUT` and `billing.InvoiceFailed` is published; an invoice voided meanwhile ends the saga, so a late answer issues
nothing.

The saga sets the invoice's outcome in this instance's memory before it records the event, so a command that follows
the event never meets the old status. An invoice that is `VOIDED`, `CREDITED` or `FAILED` is never overwritten by a
saga's outcome, and the event is then not published; an outcome that meets another outcome of the same saga, not yet
committed, fails its handling.

## Dead letters

The TypeScript library keeps the letters in MySQL and administers them in this instance (`app.deadLetters`): the same
code the hub's processor control runs. `/audit/dead-letters/**` call it directly, so they need no hub, no write token
and no HTTP round trip. The answers are the contract's: a retry is always a 200 with its result, a discard of an
unknown letter a 404 `NOT_FOUND`, and a processor other than `default` and `audit` a 400. A `limit` larger than 100
returns the whole list; nothing is cut per processor.

## Feature → file

The sources are in `src/`, the tests in `tests/`.

| Feature | File |
|---|---|
| Main: the stores, the registrations, the HTTP server, the shutdown | `main.ts` |
| Settings (`EXAMPLES_NEIGHBOUR`, `PARTNER_*`, the instance's host name) | `settings.ts` |
| The message types, with the shared schemas as overrides (`message(..., { schema })`) | `messages.ts` |
| The invoice domain's own types: the commands, the queries, the saga's private types | `billing.ts` |
| The shared schemas: `schemas/`, byte-for-byte copies of `contracts/schemas/` | `schemas/` |
| The toy: `CheckPalindrome`, `CountPalindromes` | `palindrome.ts` |
| The shared queries: `Inventory`, `Rows`, `WatchCounter`, `OpenSubscriptions`, and their callers (the scatter-gather, the list and the watch the story uses too) | `shared.ts` |
| The ring: the toy of every service, the others sent by wire name; `/ring/*`, `/toy/*` | `ring.ts` |
| The invoices: the commands' handlers, the queries, the watch; `/invoices/**` | `invoices.ts` |
| The invoicing saga `billing.Invoicing` | `invoicing-saga.ts` |
| The partner as invoicing authority: `POST /jobs`, `GET /jobs/{jobId}`, the two idempotent handlers, the webhook `POST /partner/webhook` and the reply topic | `partner.ts` |
| `examples.OrderFacts` and `/scatter/order-facts` | `facts.ts` |
| The toy and story events seen by the `default` processor, and the invoices' reactions to the story; `/events/seen` | `events.ts` |
| The `audit` processor, its replay-free notifier and its resets; `/audit/*` | `audit.ts` |
| The dead letters through the library's administration; `/audit/dead-letters/**` | `deadletters.ts` |
| The built-in schedule and `GET /schedule` | `schedule.ts` |
| The app built: every handler registered, its HTTP routes and its schedule | `service.ts` |
| HTTP: `node:http`, the parameters, the error answers | `http.ts` |
| Metrics over OTLP/gRPC | `telemetry.ts` |
| Image (built with the repository root as context; refuses copies of the schemas that drifted) | `Dockerfile` |

## Running it alone

In the sandbox, with only what it needs (the hubs, Kafka, MySQL, Grafana, and `fake-partner` for the invoices), from
the repository root:

```sh
infra/scripts/dev-hub-pki.sh
docker compose -p snodra-examples -f infra/compose.yaml up -d --build --wait example-e fake-partner
curl -s localhost:8096/info
curl -s -X POST localhost:8096/toy/command -H 'content-type: application/json' -d '{"value":"ada"}'
curl -s 'localhost:8096/toy/query?value=ada'
curl -s -X POST localhost:8096/invoices -H 'content-type: application/json' \
  -d '{"orderId":"ord-1","customer":"webhook-ada","sku":"mug","amount":10}'
curl -s localhost:8096/invoices/inv-ord-1    # PENDING at once; ISSUED about 2 seconds later
make down
```

On the host, with Node 24 (`npm ci` never with `--ignore-scripts`: the Kafka client's install script builds its
native module), against hubs, Kafka and MySQL of your own:

```sh
cd example-e
npm ci
npm run build
SNODRA_SERVER_ADDRESS=static://localhost:7002,static://localhost:7012 \
SNODRA_KAFKA_BOOTSTRAP_SERVERS=localhost:9092 \
SNODRA_STORE_SQL_URL='mysql://examples:examples@localhost:3306/example_e' \
SNODRA_STORE_SQL_DIALECT=mysql \
PARTNER_URL=http://localhost:8095 \
PARTNER_WEBHOOK_SECRET=dev-only-partner-webhook-secret \
PARTNER_REPLY_WEBHOOK=http://localhost:8096/partner/webhook \
PARTNER_TOPIC=partner.example-e.events \
node dist/main.js
```

| Variable | Default | Meaning |
|---|---|---|
| `SNODRA_SERVICE_NAME` | `example-e` | the service's name |
| `SERVER_PORT` | `8096` | the HTTP port (`8080` in the image) |
| `SNODRA_SERVER_ADDRESS` | `static://snodra-server:7000` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP_SERVERS` | `kafka:19092` | Kafka, the event store |
| `SNODRA_STORE_SQL_URL` | `mysql://examples:examples@localhost:3306/example_e` | MySQL, the message store |
| `SNODRA_STORE_SQL_DIALECT` | `mysql` | the SQL store's dialect |
| `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` | `false` (`true` in the sandbox, from `EXAMPLES_THROUGH_HUB`) | the library's setting: `true` sends every command and query through a hub, its own types' too; `false` answers a command, or a query that is not shared, of its own type in-process |
| `EXAMPLES_NEIGHBOUR` | `example-a` | the ring neighbour, one of the other four services in the five-service ring |
| `EXAMPLES_SCHEDULE`, `EXAMPLES_SCHEDULE_MIN`, `EXAMPLES_SCHEDULE_MAX` | `on`, `30s`, `60s` | the built-in schedule: a round of its own traffic every 30 s to 1 min ([contracts/http.md](../contracts/http.md#get-schedule)) |
| `PARTNER_URL` | `http://localhost:8095` | where `fake-partner`, the invoicing authority, is (`http://fake-partner:8080` in the sandbox) |
| `PARTNER_WEBHOOK_SECRET` | `dev-only-partner-webhook-secret` | the shared webhook secret (a dev-only value, not a secret) |
| `PARTNER_REPLY_WEBHOOK` | `http://localhost:8096/partner/webhook` | this service's webhook, sent with every job |
| `PARTNER_TOPIC` | `partner.example-e.events` | this service's reply topic, sent with every job |
| `SNODRA_OTLP_ENDPOINT`, `OTEL_METRIC_EXPORT_INTERVAL` | unset (no metrics), `60000` | metrics over OTLP/gRPC, every that many milliseconds |

The library's other settings (`SNODRA_*`) are those of its configuration page; the SQL store adds
`SNODRA_STORE_SQL_NOTIFY` and `SNODRA_STORE_SQL_PURGE_INTERVAL_MS`.

## Tests

`npm test` (no Docker): `tsc`, then `node --test tests/*.test.mjs`. The tests build the service on the library's
in-memory stores: the palindrome toy, the invoices (each command's rule, the idempotency of an issue, the
lookups' fallbacks, the facts, the watch's updates, the request bodies), the invoicing saga against a fake partner
(issued however the authority answers, timed out, failed, voided meanwhile, the webhook's signature checks and its
one-application-per-delivery), the partner client's error classes (real connection failures included: a refused
connect and a stalled body), the default processor's reactions, the order facts, the shared queries' handlers, the
audit handler and its resets, the dead-letter views and outcomes, the ring's by-name messages, the events seen, the
error answers and parameters, the settings and the schedule's, and the schema overrides against
`contracts/schemas/`. The behaviour shared with the other services, the schedule's rounds and whole orders included,
is tested over HTTP by the suite in [tests/](../tests/).
