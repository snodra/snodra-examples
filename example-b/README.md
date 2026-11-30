# example-b

The Rust example service: a binary on the Snodra library for Rust, the crate `snodra-messaging` 0.12.0 from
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
- **Its share of what every service does**: the four shared queries (`examples.Inventory` answers a count of 3),
  the five toy events in its `default` processor, the audit notes in its `audit` processor and their dead letters.
- **Its ring neighbour is `example-c`**: `/ring/command` and `/ring/query` send `examples.RollDice` and
  `examples.CountRolls` to it by wire name.
- **Its own traffic**: the built-in schedule sends, every 30 s to 1 min, a round of the requests its HTTP endpoints send
  (the toy, the ring, the shared queries, a counter subscription, an audit note), so an undriven sandbox shows traffic
  on the hubs' dashboards; `GET /schedule` shows its last round ([contracts/http.md](../contracts/http.md#get-schedule)).

Its state is in memory (the counters, the events seen, the audit lists, the banner outcomes) except what the library
keeps in its PostgreSQL database `example_b` (the outbox, the processed events, the dead letters, the processor
control, the external calls, the saga); the store applies its schema at startup.

## Feature → file

All sources are under `src/`.

| Feature | File |
|---|---|
| Main: the stores, the registrations, the HTTP server, the shutdown | `main.rs` |
| Settings (`EXAMPLES_NEIGHBOUR`, `DATABASE_URL`, `PARTNER_*`, the instance's host name) | `settings.rs` |
| The message types, with the shared schemas as overrides (`include_str!` of `contracts/schemas/`) | `messages.rs` |
| The toy: `Shout`, `Reverse` | `texts.rs` |
| The shared queries: `Inventory`, `Rows`, `WatchCounter`, `OpenSubscriptions`, and their callers | `shared.rs` |
| The ring: the toy of every service, the neighbour's sent by wire name; `/ring/*`, `/toy/*` | `ring.rs` |
| The toy events seen by the `default` processor; `/events/seen` | `events.rs` |
| The `audit` processor, its replay-free notifier, its resets and dead letters; `/audit/*` | `audit.rs` |
| The banner saga and its outcomes; `/banners/{jobId}` | `banner.rs` |
| The partner client, the saga's adapters (submit, poll), the reply topic and the webhook; `/printer/webhook` | `partner.rs` |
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
SNODRA_KAFKA_BOOTSTRAP=localhost:9092 \
DATABASE_URL=postgres://examples:examples@localhost:5432/example_b \
cargo run
```

| Variable | Default | Meaning |
|---|---|---|
| `SNODRA_SERVICE_NAME` | required (`example-b` in the image) | the service's name |
| `SERVER_PORT` | `8092` | the HTTP port (`8080` in the image) |
| `SNODRA_SERVER_ADDRESS` | `static://snodra-server:7000` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP` | `kafka:19092` | Kafka, the event store |
| `DATABASE_URL` | `postgres://examples:examples@localhost:5432/example_b` | PostgreSQL, the message store |
| `EXAMPLES_NEIGHBOUR` | `example-c` | the ring neighbour |
| `EXAMPLES_SCHEDULE`, `EXAMPLES_SCHEDULE_MIN`, `EXAMPLES_SCHEDULE_MAX` | `on`, `30s`, `60s` | the built-in schedule: a round of its own traffic every 30 s to 1 min ([contracts/http.md](../contracts/http.md#get-schedule)) |
| `PARTNER_URL`, `PARTNER_WEBHOOK_SECRET`, `PARTNER_REPLY_WEBHOOK`, `PARTNER_TOPIC` | see [contracts/partner.md](../contracts/partner.md) | the partner |
| `SNODRA_OTLP_ENDPOINT`, `OTEL_METRIC_EXPORT_INTERVAL` | unset (no metrics), `60000` | metrics over OTLP/gRPC, every that many milliseconds |
| `RUST_LOG` | `info` | the log filter |

The library's other settings (`SNODRA_*`) are those of its configuration page; the SQL store adds
`SNODRA_STORE_SQL_NOTIFY` and `SNODRA_STORE_SQL_PURGE_INTERVAL_MS`.

## Tests

`cargo test` (no Docker): the banner saga on the library's `SagaTestFixture` (feature `testing`), the partner client
against a local fake, the webhook check and the topic translator, the audit handler, the shared queries' pure parts,
the ring's by-name messages, the error answers, the settings and the schedule's, and the schema overrides against
`contracts/schemas/`. `cargo clippy --all-targets -- -D warnings` and `cargo fmt --check` keep it tidy. The behaviour
shared with the other services, the schedule's rounds included, is tested over HTTP by the suite in
[tests/](../tests/).
