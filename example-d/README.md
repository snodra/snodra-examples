# example-d

The Python example service: a process on the Snodra library for Python, the PyPI distribution `snodra-messaging`
0.12.3 (the package `snodra`), with the Kafka event store (`snodra-messaging-kafka`), the MongoDB message store
(`snodra-messaging-mongo`) and the OpenTelemetry instrumentation (`snodra-messaging-observability`), and an HTTP API on
FastAPI and uvicorn. It serves the HTTP API of [contracts/http.md](../contracts/http.md) and the message types of
[contracts/messages.md](../contracts/messages.md), like the other example services, connected to both hubs of the
sandbox. Python 3.13, managed with [uv](https://docs.astral.sh/uv/); the dependencies are the released packages from
PyPI, pinned in `uv.lock`.

## What it owns

- **The coin toy**: the command `examples.FlipCoin` (replies `heads` when `len(caller)` is even, else `tails`, and
  publishes `examples.CoinFlipped`) and the query `examples.CountFlips`.
- **Its share of what every service does**: the four shared queries (`examples.Inventory` answers a count of 9), the
  five toy events in its `default` processor, the audit notes in its `audit` processor and their dead letters.
- **Its ring neighbour is `example-a`**, which closes the ring: `/ring/command` and `/ring/query` send
  `examples.SendGreeting` and `examples.CountGreetings` to it by wire name. While no `example-a` runs they answer the
  hub's `NO_HANDLER` (503).
- **Its own traffic**: the built-in schedule sends, every 30 s to 1 min, a round of the requests its HTTP endpoints send
  (the toy, the ring, the shared queries, a counter subscription, an audit note), so an undriven sandbox shows traffic
  on the hubs' dashboards; `GET /schedule` shows its last round ([contracts/http.md](../contracts/http.md#get-schedule)).

Its state is in memory (the flip counts, the counters, the events seen, the audit lists) except what the library keeps
in its MongoDB database `example-d` (the outbox, the processed events, the dead letters, the processor control); the
store prepares its collections and indexes at startup.

## Dead letters go through the hub

The Python library parks the letters in the message store and works them only through the hub's processor control: it
answers the hub's list, retry, retry-all and discard actions, and has no local administration API. So
`/audit/dead-letters/**` call the hubs' HTTP API
(`/api/v1/services/example-d/processors/<processor>/dead-letters...`, see the hub's *Processor control* page) with the
hubs' write token, which `infra/scripts/dev-hub-pki.sh` writes to `infra/.secrets/hub-control/` and compose mounts
read-only into the container. The token is read at every call; the hubs in `HUB_HTTP_URL` are tried in order until
one answers. The answers are the contract's whatever the hub's shape: a retry is always a 200 with its result
(the hub's 404 and 409 included), a discard of an unknown letter a 404 `NOT_FOUND`, and a processor other than
`default` and `audit` a 400. The hub lists at most 100 letters of a processor at a time, so a larger `limit` returns
at most 100 per processor. Without the token the hubs refuse the writes, and the service answers `PERMISSION_DENIED`
(403).

## Feature → file

The sources are in `src/example_d/`, the tests in `tests/`.

| Feature | File |
|---|---|
| Main: the stores, the registrations, the HTTP server, the shutdown | `__main__.py` |
| Settings (`EXAMPLES_NEIGHBOUR`, `SNODRA_STORE_MONGO_*`, `HUB_HTTP_URL`, `HUB_WRITE_TOKEN_FILE`, the host name) | `settings.py` |
| The message types, with the shared schemas as overrides (`message_type(..., schema=, response_schema=)`) | `messages.py` |
| The shared schemas: `schemas/`, byte-for-byte copies of `contracts/schemas/`, and `shared_type` | `schemas.py` |
| The toy: `FlipCoin`, `CountFlips` (`@app.command_handler`, `@app.query_handler`, `app.publish`) | `coin.py` |
| The shared queries: `Inventory`, `Rows`, `WatchCounter`, `OpenSubscriptions`, and their callers (`gather`, `stream`, `subscribe`) | `shared.py` |
| The ring: the toy of every service, the other three sent by wire name (example-d's own by its dataclasses); `/ring/*`, `/toy/*` | `ring.py` |
| The toy events seen by the `default` processor (`@app.event_handler`); `/events/seen` | `events.py` |
| The `audit` processor, its replay-free notifier and its resets; `/audit/notes`, `/failing`, `/handled`, `/notified`, `/resets` | `audit.py` |
| The dead letters through the hubs' HTTP API; `/audit/dead-letters/**` | `deadletters.py` |
| The built-in schedule and `GET /schedule` | `schedule.py` |
| HTTP: the FastAPI app, `/info`, the parameters, the error answers | `http.py` |
| Metrics over OTLP | `telemetry.py` |
| Image (built with the repository root as context; refuses copies of the schemas that drifted) | `Dockerfile` |

## Running it alone

In the sandbox, with only what it needs (the hubs, Kafka, MongoDB, Grafana), from the repository root:

```sh
infra/scripts/dev-hub-pki.sh
docker compose -p snodra-examples -f infra/compose.yaml up -d --build --wait example-d
curl -s localhost:8094/info
curl -s -X POST localhost:8094/toy/command -H 'content-type: application/json' -d '{"value":"ada"}'
curl -s 'localhost:8094/toy/query?value=ada'
make down
```

On the host, with uv, against hubs, Kafka and MongoDB of your own:

```sh
cd example-d
uv sync
SNODRA_SERVER_ADDRESS=localhost:7002,localhost:7012 \
SNODRA_KAFKA_BOOTSTRAP=localhost:9092 \
SNODRA_STORE_MONGO_URI='mongodb://localhost:27017/?replicaSet=rs0' \
HUB_HTTP_URL=http://localhost:7001,http://localhost:7011 \
HUB_WRITE_TOKEN_FILE=../infra/.secrets/hub-control/dashboard-write.token \
uv run python -m example_d
```

| Variable | Default | Meaning |
|---|---|---|
| `SNODRA_SERVICE_NAME` | `example-d` | the service's name |
| `SERVER_PORT` | `8094` | the HTTP port (`8080` in the image) |
| `SNODRA_SERVER_ADDRESS` | `static://snodra-server:7000` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP` | `kafka:19092` | Kafka, the event store |
| `SNODRA_STORE_MONGO_URI` | `mongodb://localhost:27017/?replicaSet=rs0` | MongoDB, the message store (a replica set) |
| `SNODRA_STORE_MONGO_DATABASE` | `example-d` | the service's database |
| `EXAMPLES_NEIGHBOUR` | `example-a` | the ring neighbour, one of the other three services |
| `EXAMPLES_SCHEDULE`, `EXAMPLES_SCHEDULE_MIN`, `EXAMPLES_SCHEDULE_MAX` | `on`, `30s`, `60s` | the built-in schedule: a round of its own traffic every 30 s to 1 min ([contracts/http.md](../contracts/http.md#get-schedule)) |
| `HUB_HTTP_URL` | `http://localhost:7001` | the hubs' HTTP API, comma-separated: the dead-letter administration |
| `HUB_WRITE_TOKEN_FILE` | none | the file holding the hubs' write token |
| `SNODRA_OTLP_ENDPOINT`, `OTEL_METRIC_EXPORT_INTERVAL` | unset (no metrics), `60000` | metrics over OTLP/gRPC, every that many milliseconds |

The library's other settings (`SNODRA_*`) are those of its configuration page.

## Tests

`uv run pytest` (no Docker): the toy on the library's in-memory stores (the reply, the count, the event in the outbox),
the shared queries' handlers, the audit handler and its resets, the dead-letter calls against a fake hub, the ring's
by-name messages, the events seen, the error answers and parameters, the settings and the schedule's, and the schema
overrides against `contracts/schemas/`. `uv run ruff check` and `uv run ruff format --check` keep it tidy. The
behaviour shared with the other services, the schedule's rounds included, is tested over HTTP by the suite in
[tests/](../tests/).
