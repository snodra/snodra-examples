# example-c

The Go example service: a binary on the Snodra library for Go, the module `github.com/snodra/snodra-messaging-go`
v0.12.1, with the Kafka event store (`.../kafka`), the SQL message store on PostgreSQL (`.../sql`) and the
OpenTelemetry instrumentation (`.../observability`), and an HTTP API on the standard library's `net/http`. It serves
the HTTP API of [contracts/http.md](../contracts/http.md) and the message types of
[contracts/messages.md](../contracts/messages.md), like the other example services, connected to both hubs of the
sandbox.

## What it owns

- **The dice toy**: the command `examples.RollDice` (replies `len(player) % 6 + 1`, publishes `examples.DiceRolled`)
  and the query `examples.CountRolls`.
- **Its share of what every service does**: the four shared queries (`examples.Inventory` answers a count of 5), the
  five toy events in its `default` processor, the audit notes in its `audit` processor and their dead letters.
- **Its ring neighbour is `example-d`**: `/ring/command` and `/ring/query` send `examples.FlipCoin` and
  `examples.CountFlips` to it by wire name. While no `example-d` runs they answer the hub's `NO_HANDLER` (503).
- **Its own traffic**: the built-in schedule sends, every 30 s to 1 min, a round of the requests its HTTP endpoints send
  (the toy, the ring, the shared queries, a counter subscription, an audit note), so an undriven sandbox shows traffic
  on the hubs' dashboards; `GET /schedule` shows its last round ([contracts/http.md](../contracts/http.md#get-schedule)).

Its state is in memory (the roll counts, the counters, the events seen, the audit lists) except what the library keeps
in its PostgreSQL database `example_c` (the outbox, the processed events, the dead letters, the processor control); the
store applies its schema at startup.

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
| Settings (`EXAMPLES_NEIGHBOUR`, `SNODRA_STORE_SQL_URL`, `HUB_HTTP_URL`, `HUB_WRITE_TOKEN_FILE`, the host name) | `settings.go` |
| The message types, with the shared schemas as overrides (`JSONSchema()`, `ResponseJSONSchema()`) | `messages.go` |
| The shared schemas: `//go:embed` of `schemas/`, byte-for-byte copies of `contracts/schemas/` | `schemas.go` |
| The toy: `RollDice`, `CountRolls` | `dice.go` |
| The shared queries: `Inventory`, `Rows`, `WatchCounter`, `OpenSubscriptions`, and their callers | `shared.go` |
| The ring: the toy of every service, the neighbour's sent by wire name; `/ring/*`, `/toy/*` | `ring.go` |
| The toy events seen by the `default` processor; `/events/seen` | `events.go` |
| The `audit` processor, its replay-free notifier and its resets; `/audit/notes`, `/failing`, `/handled`, `/notified`, `/resets` | `audit.go` |
| The dead letters through the hubs' HTTP API; `/audit/dead-letters/**` | `deadletters.go` |
| The built-in schedule and `GET /schedule` | `schedule.go` |
| HTTP: the router, `/info`, the parameters, the error answers | `http.go` |
| Metrics over OTLP | `telemetry.go` |
| Image (built with the repository root as context; refuses copies of the schemas that drifted) | `Dockerfile` |

## Running it alone

In the sandbox, with only what it needs (the hubs, Kafka, PostgreSQL, Grafana), from the repository root:

```sh
infra/scripts/dev-hub-pki.sh
docker compose -p snodra-examples -f infra/compose.yaml up -d --build --wait example-c
curl -s localhost:8093/info
curl -s -X POST localhost:8093/toy/command -H 'content-type: application/json' -d '{"value":"ada"}'
curl -s 'localhost:8093/toy/query?value=ada'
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
go run .
```

| Variable | Default | Meaning |
|---|---|---|
| `SNODRA_SERVICE_NAME` | `example-c` | the service's name |
| `SERVER_PORT` | `8093` | the HTTP port (`8080` in the image) |
| `SNODRA_SERVER_ADDRESS` | `static://snodra-server:7000` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP` | `kafka:19092` | Kafka, the event store |
| `SNODRA_STORE_SQL_URL` | `postgres://examples:examples@localhost:5432/example_c` | PostgreSQL, the message store |
| `EXAMPLES_NEIGHBOUR` | `example-d` | the ring neighbour |
| `EXAMPLES_SCHEDULE`, `EXAMPLES_SCHEDULE_MIN`, `EXAMPLES_SCHEDULE_MAX` | `on`, `30s`, `60s` | the built-in schedule: a round of its own traffic every 30 s to 1 min ([contracts/http.md](../contracts/http.md#get-schedule)) |
| `HUB_HTTP_URL` | `http://localhost:7001` | the hubs' HTTP API, comma-separated: the dead-letter administration |
| `HUB_WRITE_TOKEN_FILE` | none | the file holding the hubs' write token |
| `SNODRA_OTLP_ENDPOINT`, `OTEL_METRIC_EXPORT_INTERVAL` | unset (no metrics), `60000` | metrics over OTLP/gRPC, every that many milliseconds |

The library's other settings (`SNODRA_*`) are those of its configuration page; the SQL store adds
`SNODRA_STORE_SQL_NOTIFY` and `SNODRA_STORE_SQL_PURGE_INTERVAL_MS`.

## Tests

`go test -race ./...` (no Docker): the toy on the library's in-memory stores (the reply, the count, the event in the
outbox), the shared queries' handlers, the audit handler and its resets, the dead-letter calls against a fake hub, the
ring's by-name messages, the events seen, the error answers and parameters, the settings and the schedule's, and the
schema overrides against `contracts/schemas/`. `go vet ./...` and `gofmt -l .` keep it tidy. The behaviour shared with
the other services, the schedule's rounds included, is tested over HTTP by the suite in [tests/](../tests/).
