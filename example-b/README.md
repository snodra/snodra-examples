# example-b

The Rust example service: a binary on the Snodra library for Rust, the crate `snodra-messaging` 0.18.2 from
crates.io, with the Kafka event store (`snodra-messaging-kafka`) and the SQL message store on PostgreSQL
(`snodra-messaging-sqlx`, feature `postgres`), and an HTTP API on axum. It serves the HTTP API of
[contracts/http.md](../contracts/http.md) and the message types of [contracts/messages.md](../contracts/messages.md),
like the other example services, connected to both hubs of the sandbox.

## What it owns

- **The shout toy**: the command `examples.Shout` (publishes `examples.TextShouted`) and the query `examples.Reverse`
  (publishes `examples.TextReversed`).
- **The banner saga**: every shout gets a banner printed by `fake-partner`, which answers by webhook, on the reply
  topic `partner.example-b.events`, or when polled ([contracts/partner.md](../contracts/partner.md)); the saga gives
  it 30 seconds. Its commands go to idempotent handlers whose calls the message store records, so a command the saga
  relay sends twice reaches the partner once.
- **The stock of the order story** ([contracts/messages.md, Stock](../contracts/messages.md#stock-example-b)): the
  commands `stock.ReserveStock` (out of stock, the handler fails: a caller gets `HANDLER_ERROR`), `stock.ReleaseStock`
  and `stock.Restock`, the queries `stock.GetStockLevel`, `stock.ListStock` (streaming) and `stock.WatchStockLevel`
  (a subscription), and the events `stock.StockReserved`, `stock.StockReleased`, `stock.StockRestocked` and
  `stock.StockLow`; over HTTP, `/stock/{sku}/reserve|release|restock`, `/stock/{sku}`, `/stock` and
  `/stock/{sku}/watch`. A cancelled order releases its reservation, a completed one commits it.
- **The restock saga** `stock.Restocking`: every `stock.StockLow` orders 100 units from `fake-partner` as the supplier,
  which answers by webhook, on the reply topic or when polled, like the banner's printer; the saga gives it
  30 seconds, and a restock that fails while it is still the SKU's ordered one marks the SKU `FAILED`.
- **Its share of what every service does**: the five shared queries (`examples.Inventory` answers a count of 3;
  `examples.OrderFacts` answers the status of the order's reservation and the stock events published for it, and
  `GET /scatter/order-facts` gathers it from every instance), the six toy events and the nineteen story events in its
  `default` processor, the audit notes in its `audit` processor and their dead letters.
- **Its ring neighbour is `example-c`**: `/ring/command` and `/ring/query` send `examples.RollDice` and
  `examples.CountRolls` to it by wire name.
- **Its own traffic**: the built-in schedule sends, every 30 s to 1 min, a round of the requests its HTTP endpoints send
  (a reservation of 85 of a fresh SKU, which starts a restock, and the SKU's level, the toy, the ring, the shared
  queries and the order facts, a counter subscription, an audit note), so an undriven sandbox shows traffic on the hubs'
  dashboards. In the sandbox every command and query crosses a hub, those to `example-b` itself too: the reservation,
  the level, the toy and the restock saga's commands as well as the ring, the shared queries, the order facts and the
  subscription (`infra/compose.yaml` sets the library's `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` from
  `EXAMPLES_THROUGH_HUB`). With the library's default, off, a command, or a point query not registered as shared, of a
  type `example-b` handles is answered inside it, without a hub. `GET /schedule` shows its last round
  ([contracts/http.md](../contracts/http.md#get-schedule)).

Its state is in memory (the counters, the events seen, the audit lists, the banner outcomes, the stock and its
reservations) except what the library keeps in its PostgreSQL database `example_b` (the outbox, the processed events,
the dead letters, the processor control, the external calls, the sagas); the store applies its schema at startup.
The stock is per instance: with several instances of `example-b`, an SKU's level and an order's reservation may sit on
another instance than the one you ask, so ask each, or all of them with `GET /scatter/order-facts?orderId=<id>`. In the
sandbox the stock commands, which carry the order id (or the SKU) as routing key, reach the same instance for one key
through either hub; `GET /stock/{sku}` sends `stock.GetStockLevel`, a query the hub sends to any instance, so under
`make scale` it may answer another instance's level.

A stock command whose event cannot be published takes its change back and fails with the library's retryable marker
(`MessagingError::RetryableExternal`): the fulfilment saga's relay sends it again, and a caller over HTTP gets a 502
`HANDLER_ERROR` and may send it again. When only `stock.StockLow` cannot be published, the reservation happened, so
`stock.ReserveStock` succeeds: only the restock order is taken back (the next reservation that leaves the level low
orders it again), and the failure is logged. A cancelled order whose `stock.StockReleased` cannot be published takes its release back and is handled again.

## Feature → file

All sources are under `src/`.

| Feature | File |
|---|---|
| Main: the stores, the registrations, the HTTP server, the shutdown | `main.rs` |
| Settings (`EXAMPLES_NEIGHBOUR`, `DATABASE_URL`, `PARTNER_*`, the instance's host name) | `settings.rs` |
| The message types, with the shared schemas as overrides (`include_str!` of `contracts/schemas/`) | `messages.rs` |
| The order story's message types: the stock, the nineteen story events, `OrderFacts`, the restock saga's types | `story_messages.rs` |
| The toy: `Shout`, `Reverse` | `texts.rs` |
| The shared queries: `Inventory`, `Rows`, `WatchCounter`, `OpenSubscriptions`, and their callers | `shared.rs` |
| The ring: the toy of every service, the neighbour's sent by wire name; `/ring/*`, `/toy/*` | `ring.rs` |
| The toy and story events seen by the `default` processor, and the stock's reactions to the orders; `/events/seen` | `events.rs` |
| The `audit` processor, its replay-free notifier, its resets and dead letters; `/audit/*` | `audit.rs` |
| The banner saga and its outcomes; `/banners/{jobId}` | `banner.rs` |
| The partner client, the banner saga's adapters (submit, poll), the reply topic and the webhook, for both sagas; `/printer/webhook` | `partner.rs` |
| The stock domain: the state, its commands and queries, the watch updates; `/stock/*` | `stock.rs` |
| The restock saga, its supplier adapters (order, poll) and its failure | `restock.rs` |
| The order facts: `examples.OrderFacts` and `/scatter/order-facts` | `facts.rs` |
| The built-in schedule and `GET /schedule` | `schedule.rs` |
| HTTP: the router, `/info`, the error answers | `http.rs` |
| Metrics over OTLP | `telemetry.rs` |
| Image (built with the repository root as context) | `Dockerfile` |

## Running it alone

In the sandbox, with only what it needs (the hubs, Kafka, PostgreSQL, Grafana; `fake-partner` for the banners), from
the repository root:

```sh
infra/scripts/dev-hub-pki.sh
docker compose -p snodra-examples -f infra/compose.yaml up -d --build --wait example-b fake-partner
curl -s localhost:8092/info
curl -s -X POST localhost:8092/toy/command -H 'content-type: application/json' -d '{"value":"webhook-ada"}'
curl -s localhost:8092/banners/banner-webhook-ada
make down
```

On the host, with Rust 1.99.1 (`rust-toolchain.toml`), `protoc` and `cmake`, against hubs, Kafka and PostgreSQL of
your own:

```sh
cd example-b
SNODRA_SERVICE_NAME=example-b \
SNODRA_SERVER_ADDRESS=static://localhost:7002,static://localhost:7012 \
SNODRA_KAFKA_BOOTSTRAP_SERVERS=localhost:9092 \
DATABASE_URL=postgres://examples:examples@localhost:5432/example_b \
cargo run
```

| Variable | Default | Meaning |
|---|---|---|
| `SNODRA_SERVICE_NAME` | required (`example-b` in the image) | the service's name |
| `SERVER_PORT` | `8092` | the HTTP port (`8080` in the image) |
| `SNODRA_SERVER_ADDRESS` | `static://snodra-server:7000` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP_SERVERS` | `kafka:19092` | Kafka, the event store |
| `DATABASE_URL` | `postgres://examples:examples@localhost:5432/example_b` | PostgreSQL, the message store |
| `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` | `false` (`true` in the sandbox, from `EXAMPLES_THROUGH_HUB`) | the library's setting: `true` sends every command and query through a hub, its own types' too; `false` answers a command, or a point query not registered as shared, of its own type in-process |
| `EXAMPLES_NEIGHBOUR` | `example-c` | the ring neighbour |
| `EXAMPLES_SCHEDULE`, `EXAMPLES_SCHEDULE_MIN`, `EXAMPLES_SCHEDULE_MAX` | `on`, `30s`, `60s` | the built-in schedule: a round of its own traffic every 30 s to 1 min ([contracts/http.md](../contracts/http.md#get-schedule)) |
| `PARTNER_URL`, `PARTNER_WEBHOOK_SECRET`, `PARTNER_REPLY_WEBHOOK`, `PARTNER_TOPIC` | see [contracts/partner.md](../contracts/partner.md) | the partner |
| `SNODRA_OTLP_ENDPOINT`, `OTEL_METRIC_EXPORT_INTERVAL` | unset (no metrics), `60000` | metrics over OTLP/gRPC, every that many milliseconds |
| `RUST_LOG` | `info` | the log filter |

The library's other settings (`SNODRA_*`) are those of its configuration page; the SQL store adds
`SNODRA_STORE_SQL_NOTIFY` and `SNODRA_STORE_SQL_PURGE_INTERVAL_MS`.

## Tests

`cargo test` (no Docker): the banner and restock sagas on the library's `SagaTestFixture` (feature `testing`), the
stock and its order facts, the partner client against a local fake, the webhook check and the topic translator (a
banner or a restock), the audit handler, the shared queries' pure parts, the ring's by-name messages, the error
answers, the settings and the schedule's, and the schema overrides against `contracts/schemas/`.
`cargo clippy --all-targets -- -D warnings` and `cargo fmt --check` keep it tidy. The behaviour shared with the other
services, the schedule's rounds included, is tested over HTTP by the suite in [tests/](../tests/).
