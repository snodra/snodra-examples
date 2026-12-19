# example-a

The Kotlin example service: a Spring Boot application on the Snodra library for Kotlin,
`com.damoreira.snodra:snodra-messaging` 0.13.2 from Maven Central, with the Kafka event store
(`snodra-messaging-kafka`) and the MongoDB message store (`snodra-messaging-mongo`). It serves the HTTP API of
[contracts/http.md](../contracts/http.md) and the message types of [contracts/messages.md](../contracts/messages.md),
like the other example services, connected to both hubs of the sandbox.

## What it owns

- **The greetings toy**: the command `examples.SendGreeting` (publishes `examples.GreetingDelivered`) and the query
  `examples.CountGreetings`, a count per name in memory.
- **The postcard saga**: every greeting gets a postcard printed by `fake-partner`, which answers by webhook, on the
  reply topic `partner.example-a.events`, or when polled ([contracts/partner.md](../contracts/partner.md)); the saga
  gives it 30 seconds.
- **The orders of the order story** ([contracts/messages.md](../contracts/messages.md#the-story)): the commands
  `orders.PlaceOrder`, `orders.CancelOrder`, `orders.ConfirmOrder` and `orders.CompleteOrder` (each publishes its
  `orders.*` event), the query `orders.GetOrder`, the streaming query `orders.ListOrders` and the subscription query
  `orders.WatchOrder`, served over HTTP as `/orders/**`.
- **The fulfilment saga** `orders.Fulfilment`, the story's one orchestration saga: each placed order reserves its stock
  (example-b), is paid within 20 s (example-c), shipped (example-d), confirmed and completed; a declined payment, the
  payment deadline, a cancelled shipment or a command that failed for good cancels the order, and the cancellation
  undoes in reverse what was done (the shipment, the payment, the stock). It sends the other services' commands by
  wire name, each with the order id as routing key.
- **Its share of what every service does**: the five shared queries (`examples.Inventory` answers a count of 7;
  `examples.OrderFacts` the order's status and the `orders.*` events published for it), the six toy events and the
  nineteen story events in its `default` processor (a dispatched shipment, a refunded payment, released stock and a
  cancelled shipment set the order's flags; the billing events set its invoice fields: `billing.InvoiceIssued` marks it
  invoiced with its `number`, `billing.InvoiceVoided` its status `VOIDED`, `billing.CreditNoteIssued` `CREDITED` with
  the credit note's id), the audit notes in its `audit` processor and their dead letters. `GET /orders/{orderId}` also
  asks `billing.GetInvoice{invoiceId: inv-<orderId>}` of `example-e` and answers the reply's status, number and credit
  note in those fields; when billing is absent (no handler, no hub, a failure) the locally recorded values stand.
- **Its ring neighbour is `example-b`**: `/ring/command` and `/ring/query` send `examples.Shout` and
  `examples.Reverse` to it by wire name.
- **Its own traffic**: the built-in schedule sends, every 30 s to 1 min, a round of the requests its HTTP endpoints send
  (an order and its query, the toy, the ring, the shared queries and the order facts, a counter subscription, an audit
  note), so an undriven sandbox shows traffic on the hubs' dashboards. In the sandbox every command and query crosses a
  hub, those to `example-a` itself too: the order, its query, the toy and the fulfilment saga's own `orders.*` commands
  as well as the ring, the shared queries, the order facts, the subscription and the saga's commands to the other
  services (`infra/compose.yaml` turns on the library's `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` with
  `EXAMPLES_THROUGH_HUB`). With the library's default, off, a command, or a point query not declared shared, of a type
  `example-a` handles is answered inside it, without a hub. Its orders walk the story's outcomes by the round's number,
  seven rounds to a turn (completed twice, out of stock, declined, a slow partner, the payment deadline, never
  invoiced: the shipment waits the invoice deadline and is cancelled `NOT_INVOICED`, so the order ends `CANCELLED` with
  `SHIPMENT_CANCELLED`); `GET /schedule` shows its last round ([contracts/http.md](../contracts/http.md#get-schedule)).

Its state is in memory (counts, counters, the events seen, the audit lists, the postcard outcomes, the orders and their
facts) except what the library keeps in its MongoDB database `example-a` (the outbox, the processed events, the dead
letters, the sagas). An orders command whose event cannot be published takes its change back and fails with the
library's retryable marker (`RetryableExternalException`): a caller that sends it again (over HTTP, where it is a 502
`HANDLER_ERROR`) publishes then, and the fulfilment saga's relay sends it again. The orders are per instance: with
several instances of `example-a`, an order may sit on another instance than the one you ask, so ask each, or all of
them with `GET /scatter/order-facts?orderId=<id>`. In the sandbox the orders commands, which carry the order id as
routing key, all reach the same instance of an order through either hub; `GET /orders/{orderId}` sends
`orders.GetOrder`, a query the hub sends to any instance, so under `make scale` it may answer 404 for an order another
instance holds.

When the owner of a step is not running (`example-b`, `example-c` or `example-d` stopped), the order is held, not
failed at once: the saga's relay keeps retrying the command, and the commands the saga records after it wait behind it.
An order whose `stock.ReserveStock` or `payments.AuthorizePayment` is still held at its 20-second payment deadline
ends `CANCELLED` with `PAYMENT_TIMEOUT` once the held command has gone through or been given up; a command held after
the payment was authorized lets the order go on when its owner is back in time, and otherwise ends it `STEP_FAILED`
with `<command>: EXHAUSTED` ([contracts/messages.md, The story's sagas](../contracts/messages.md#the-storys-sagas)).

## Feature → file

All sources are under `src/main/kotlin/com/damoreira/snodra/examples/a/`.

| Feature | File |
|---|---|
| Main class | `ExampleAApplication.kt` |
| Settings (`EXAMPLES_NEIGHBOUR`, `PARTNER_*`, the instance's host name) | `Settings.kt`, `src/main/resources/application.yaml` |
| The message types, with the shared schemas as overrides | `Messages.kt`, `StoryMessages.kt`, `build.gradle.kts` (copies `contracts/schemas/`) |
| The toy: `SendGreeting`, `CountGreetings` | `Greetings.kt` |
| The shared queries: `Inventory`, `Rows`, `WatchCounter`, `OpenSubscriptions` | `SharedTypes.kt` |
| The shared query `OrderFacts` | `OrderFacts.kt` |
| The orders: their commands, queries, flags, invoice fields and facts | `Orders.kt` |
| The fulfilment saga | `FulfilmentSaga.kt` |
| The story events in the `default` processor and their reactions | `StoryEvents.kt` |
| The ring: the toy of every service, the neighbour's sent by wire name | `Ring.kt` |
| The toy and story events seen by the `default` processor | `EventsSeen.kt` |
| The `audit` processor, its replay-free notifier and its resets | `Audit.kt` |
| The postcard saga | `PostcardSaga.kt` |
| The partner client and the saga's adapter (submit, poll, the reply topic) | `Partner.kt`, `PartnerAdapter.kt` |
| The postcard outcomes | `Postcards.kt` |
| The registration refusals shown by `/info` | `Registration.kt` |
| The built-in schedule and `GET /schedule` | `Schedule.kt` (its settings are read by `ExampleAApplication.kt`) |
| HTTP: `/info` | `InfoController.kt` |
| HTTP: `/ring/*`, `/toy/*` | `ToyController.kt` |
| HTTP: `/events/seen` | `EventsController.kt` |
| HTTP: `/inventory`, `/scatter/inventory`, `/scatter/order-facts`, `/stream/rows`, `/subscribe/*`, `/counters/*` | `SharedQueriesController.kt` |
| HTTP: `/orders/**` | `OrdersController.kt` |
| HTTP: `/audit/*` | `AuditController.kt` |
| HTTP: `/printer/webhook`, `/postcards/{jobId}` | `PostcardsController.kt` |
| HTTP: the error answers | `Errors.kt` |
| Image (built with the repository root as context) | `Dockerfile` |

## Running it alone

In the sandbox, with only what it needs (the hubs, Kafka, MongoDB, Grafana; `fake-partner` for the postcards), from
the repository root:

```sh
infra/scripts/dev-hub-pki.sh
docker compose -p snodra-examples -f infra/compose.yaml up -d --build --wait example-a fake-partner
curl -s localhost:8091/info
curl -s -X POST localhost:8091/toy/command -H 'content-type: application/json' -d '{"value":"webhook-ada"}'
make down
```

On the host, with JDK 25, against hubs, Kafka and MongoDB of your own:

```sh
cd example-a
SNODRA_SERVER_ADDRESS=static://localhost:7002,static://localhost:7012 \
SNODRA_KAFKA_BOOTSTRAP_SERVERS=localhost:9092 \
SNODRA_STORE_MONGO_URI='mongodb://localhost:27017/example-a?replicaSet=rs0&directConnection=true' \
./gradlew bootRun
```

| Variable | Default | Meaning |
|---|---|---|
| `SERVER_PORT` | `8091` | the HTTP port (`8080` in the sandbox) |
| `SNODRA_SERVER_ADDRESS` | `static://localhost:7002,static://localhost:7012` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP_SERVERS` | `localhost:9092` | Kafka, the event store |
| `SNODRA_STORE_MONGO_URI` | `mongodb://localhost:27017/example-a?replicaSet=rs0&directConnection=true` | MongoDB, a replica set |
| `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` | `false` (`true` in the sandbox, from `EXAMPLES_THROUGH_HUB`) | the library's shared setting: `true` sends every command and query through a hub, its own types' too; `false` answers a command, or a point query not declared shared, of its own type in-process |
| `EXAMPLES_NEIGHBOUR` | `example-b` | the ring neighbour |
| `EXAMPLES_SCHEDULE`, `EXAMPLES_SCHEDULE_MIN`, `EXAMPLES_SCHEDULE_MAX` | `on`, `30s`, `60s` | the built-in schedule: a round of its own traffic every 30 s to 1 min ([contracts/http.md](../contracts/http.md#get-schedule)) |
| `PARTNER_URL`, `PARTNER_WEBHOOK_SECRET`, `PARTNER_REPLY_WEBHOOK`, `PARTNER_TOPIC` | see [contracts/partner.md](../contracts/partner.md) | the partner |
| `SNODRA_OTLP_METRICS_ENABLED`, `SNODRA_OTLP_METRICS_ENDPOINT`, `SNODRA_OTLP_METRICS_STEP` | `false`, `http://localhost:4318/v1/metrics`, `60s` | metrics over OTLP/HTTP |

## Tests

`./gradlew test` (JDK 25, no Docker): the greeting handler, the orders and the order facts on the library's in-memory
buses, the billing reactions and the order GET's invoice fields on a stubbed query bus, the postcard and fulfilment
sagas on its saga fixture, the ring's by-name messages, the events seen, the schedule's settings and the outcomes its
orders walk, and the schema overrides against `contracts/schemas/`. The
behaviour shared with the other services, the schedule's rounds and whole orders included, is tested over HTTP by the
suite in [tests/](../tests/).
