# Snodra examples

Example services for the [Snodra](https://snodra.damoreira.com/) messaging suite, one per official library, running
together in a local sandbox: two hubs (`snodra/snodra-server` 0.8.0), the event browser
(`snodra/snodra-event-browser` 0.3.4), Kafka, MongoDB, PostgreSQL and Grafana with the Snodra dashboards.

> Work in progress: the sandbox's infrastructure and test harness are in place; the example services follow.

## Requirements

Docker with Compose v2, `make`, and [uv](https://docs.astral.sh/uv/) for the tests.

## Commands

| Command | What it does |
|---|---|
| `make up` | generates the dev-only secrets (`infra/.secrets/`, git-ignored), starts the sandbox and prints the addresses |
| `make quiet` | the same, with the examples' built-in schedule off |
| `make scale SERVICE=<name> N=<n>` | runs `n` instances of one example service (Docker picks the example services' host ports: `make ps`) |
| `make down` | removes the sandbox's containers, volumes and networks, and nothing else |
| `make test` | runs the tests under `quiet`, then restores the schedule if it was on |
| `make test-all` | the same, the disruptive tests included |
| `make test-clean` | checks that `make down` leaves nothing behind (brings the sandbox down) |
| `make logs [SERVICE=<name>]`, `make ps` | the sandbox's logs and containers |

Addresses: the hubs' dashboards on <http://localhost:7001/> and <http://localhost:7011/> (gRPC on 7002 and 7012),
Grafana on <http://localhost:3000/>. Every host port is an environment variable with that default (`HUB_HTTP_PORT`,
`HUB_GRPC_PORT`, `HUB2_HTTP_PORT`, `HUB2_GRPC_PORT`, `GRAFANA_PORT`), for example
`make up GRAFANA_PORT=13000`.

## The built-in schedule

After `make up` there is nothing to drive: every example service sends its own traffic, a round every 30 s to 1 min
(the toy, the ring to its neighbour, the shared queries, a counter subscription and an audit note, whose every sixth
one fails on purpose and parks a dead letter on every service), so the hubs' dashboards fill with the topology, the
traffic, the catalogue, the connected instances, the events and the dead letters. `make scale SERVICE=example-c N=2`
adds a second instance, which runs its own schedule. The rounds are described in
[contracts/http.md, GET /schedule](contracts/http.md#get-schedule), which also answers the last one;
`EXAMPLES_SCHEDULE_MIN` and `EXAMPLES_SCHEDULE_MAX` change the pace, for example
`make up EXAMPLES_SCHEDULE_MIN=5s EXAMPLES_SCHEDULE_MAX=10s`. `make quiet` turns the schedule off; the tests run under
it and turn it back on afterwards when it was on.

## Licence

Apache License 2.0, see [LICENSE](LICENSE).
