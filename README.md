<p align="center">
  <img alt="Snodra mascot" src="docs/assets/brand/svg/snodra.svg" width="160">
</p>

<h1 align="center">Snodra Examples</h1>

<p align="center">
  Five example services, one on each official Snodra library, running together in a local sandbox with two hubs, Kafka and a fake partner.
</p>

<p align="center">
  <a href="https://snodra.damoreira.com/docs/"><img alt="docs" src="https://img.shields.io/badge/docs-snodra.damoreira.com-0B5FFF"></a>
  <a href="LICENSE"><img alt="license" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
</p>

---

## What it is

Snodra is a messaging suite for services: a stateless gRPC hub, Snodra Server, routes each command and query to a
live instance of the service that handles it, while events go through Kafka and each service keeps its state in its
own database. The official libraries for Kotlin, Rust, Go, Python and TypeScript speak the same protocol, so services
written with any of them work together in front of the hub and on the event store.

This repository shows that in practice. It holds five example services, `example-a` (Kotlin), `example-b` (Rust),
`example-c` (Go), `example-d` (Python) and `example-e` (TypeScript), each on the released Snodra library of its
language, together with a fake external partner, the message and HTTP contracts they all follow, a Docker Compose
sandbox and an end-to-end test suite. Every service serves the same HTTP API and the same kinds of messages: a small
"toy" of its own (a command, a query and an event), calls to its neighbour in a ring, five queries shared by all five
services, an audit processor with dead letters, and a partner saga on each of the five services.

On top of that runs an **order story** across the five services. `example-a` takes orders, `example-b` keeps the
stock, `example-c` takes the payments, `example-d` ships them and `example-e` invoices them; each domain has its
commands, queries and events, and every service consumes every story event. One orchestration saga on `example-a`,
`orders.Fulfilment`, takes each order through stock, payment and shipping and undoes what was done when a step fails.
Four partner sagas get their answer from `fake-partner`, which plays the supplier, the payment gateway, the carrier
and the invoicing/tax authority.

When you run it, nobody has to drive it. Every service sends its own traffic on a schedule, so after a minute the hubs'
dashboards show the topology and the traffic between the five services, the types and their owners, the schema
catalogue, the event processors, the events on Kafka, orders that complete and orders that are cancelled, and, after a
few minutes, dead letters. Grafana shows the metrics of the hubs and of the services.

## Contents

- [How to run it](#how-to-run-it)
- [What to open](#what-to-open)
- [The built-in schedule](#the-built-in-schedule)
- [The commands](#the-commands)
- [How the services talk to each other](#how-the-services-talk-to-each-other)
- [The services](#the-services)
- [The infrastructure](#the-infrastructure)
- [The parameters](#the-parameters)
- [The tests](#the-tests)
- [The contracts](#the-contracts)
- [Repository layout](#repository-layout)

## How to run it

You need:

- Docker with Docker Compose 2.24.4 or later (the compose files use `env_file` with `required: false`, from 2.24.0,
  and the `!override` tag, from 2.24.4; tested with 2.39.2);
- `make`;
- `openssl` and `curl` (the Makefile and `infra/scripts/dev-hub-pki.sh` use them);
- [uv](https://docs.astral.sh/uv/), for the tests only.

The services are built inside Docker, so no JDK, Rust, Go, Python or Node toolchain is needed on the host. From the
repository root:

```sh
make up
```

`make up` generates the sandbox's dev-only secrets (the hubs' write token, in the git-ignored `infra/.secrets/`),
builds the five images (and the catalogue add-on's, from its release tag on GitHub), starts the sandbox, waits until every container is healthy and prints the addresses. The first
run takes several minutes, because it downloads the images and builds the services, and the builds need memory: give
the Docker VM a few gigabytes, or a build may stop when it runs out.

The host ports are 7001, 7002, 7011, 7012, 3000 and 8091 to 8096 (8095 is `fake-partner`'s). Each one is a variable
that you can set when it is
taken, for make and compose alike, for example `make up GRAFANA_PORT=13000 EXAMPLE_A_PORT=18091` (the full list is in
[The parameters](#the-parameters)). If another sandbox already holds these ports, stop it first, or move this one with
the variables: Docker cannot publish a host port that is already in use.

When you are done:

```sh
make down
```

`make down` removes the sandbox's containers, volumes and networks, and nothing else.

## What to open

The pinned versions of what you will see:

| Component | Version |
|---|---|
| Snodra Server (two hubs) | `snodra/snodra-server:0.14.0` |
| Snodra event browser | `snodra/snodra-event-browser:0.5.0` |
| Snodra schema catalogue add-on | `snodra-catalog` 0.2.0, built from its release tag `v0.2.0` (`snodra/snodra-catalog:0.2.0` once it is on Docker Hub) |
| Kotlin library (`example-a`) | `com.damoreira.snodra:snodra-messaging` 0.14.0 |
| Rust library (`example-b`) | `snodra-messaging` 0.18.2 |
| Go library (`example-c`) | `github.com/snodra/snodra-messaging-go` v0.25.1 |
| Python library (`example-d`) | `snodra-messaging` 0.23.1 |
| TypeScript library (`example-e`) | `snodra-messaging` 0.6.0 |
| Kafka | `apache/kafka:4.4.0` |
| MongoDB | `mongo:8.3.17` |
| PostgreSQL | `postgres:18` |
| MySQL | `mysql:8.4` |
| Grafana (otel-lgtm) | `grafana/otel-lgtm:0.38.1` |

The hub's dashboard is at <http://localhost:7001/>. Its pages, and what the schedule makes appear on them:

| Page | Address | What you see |
|---|---|---|
| Overview | <http://localhost:7001/#/overview> | The traffic graph and the requests by sender and type: the ring between the five services, each service's requests to its own toy and story types and its sagas' commands, the shared queries (`examples.OrderFacts` among them) and the fulfilment saga's commands from `example-a` to the other four, from the first round of each service, within a minute of `make up` returning. |
| Services | <http://localhost:7001/#/services> | The five example services, the event browser and the catalogue add-on, one live instance each, as soon as `make up` returns. |
| Types | <http://localhost:7001/#/types> | Every command and query type with its owners at once, the order story's included; the senders and the request counts appear with the first rounds. Which types get traffic is listed below. |
| Catalogue | <http://localhost:7001/#/catalog> | The contracts (schemas) each service declares for the types it handles and the events it consumes, the order story's commands and queries under their owner and its nineteen events under all five services, as soon as `make up` returns. With the `snodra-catalog` add-on each row has its **Last check** (`new` for the sandbox's first version of each contract), the History section lists the versions it recorded that are no longer live, the Audit tab who registered what, and the Deprecate, Retire, Policy and Accept actions take the write token in `infra/.secrets/hub-control/dashboard-write.token`. |
| Processors | <http://localhost:7001/#/processors> | The `default` and `audit` event processors of each service, with their consumer groups, state, lag and counts, which move with every round; each `default` processor lists the nineteen story events. |
| Dead letters | <http://localhost:7001/#/dead-letters> | The audit notes that fail on purpose. Every sixth round of a service publishes one, and every service parks it. After each service's sixth round, 3 to 6 minutes after `make up`, every `audit` processor holds five letters, one per publishing service, and the count grows by five every 3 to 6 minutes after that. The order story parks nothing. |
| Events | <http://localhost:7001/#/events> | The records of the `snodra.events` topic: the toy events, the audit notes, the sagas' events and the order story's events, from the first round. An order's events are keyed by its id, so a search by key shows one order's whole story; `curl -s localhost:8091/orders` lists the orders `example-a`'s schedule placed, with their ids and how each ended. |

**What the dashboard shows of the types.** A hub counts the requests that cross it, over the last 5 minutes, and in
the sandbox every command and query crosses a hub, those a service sends to its own types included
(`EXAMPLES_THROUGH_HUB`, [The parameters](#the-parameters)). So the Types page and the Overview's traffic graph show
traffic on every type that some round sends, with its owner among the senders when it sends to itself. Measured on one
run with the default pace, within 10 minutes of `make up` returning:

- **with traffic, from the first round of each service:** the ten toy commands and queries (from the owner and from
  its predecessor in the ring); `examples.Inventory`, `examples.Rows`, `examples.WatchCounter` and
  `examples.OrderFacts`, from all five; the story command and point query of each service, sent to itself
  (`orders.PlaceOrder` and `orders.GetOrder`, `stock.ReserveStock` and `stock.GetStockLevel`,
  `payments.AuthorizePayment` and `payments.GetPayment`, `shipping.CreateShipment` and `shipping.GetShipment`,
  `billing.IssueInvoice` and `billing.GetInvoice`); the fulfilment saga's `stock.ReserveStock`,
  `payments.AuthorizePayment`, `payments.CapturePayment` and `shipping.CreateShipment` to the other services and its
  own `orders.ConfirmOrder` and `orders.CompleteOrder`; the partner sagas' commands to their own service
  (`examples.PrintPostcard`, `examples.PrintBanner`, `stock.OrderFromSupplier`, `stock.Restock`,
  `payments.SubmitToGateway`, `shipping.RequestLabel`, `shipping.MarkDelivered`, `billing.SubmitInvoice`); and,
  from the first round whose value has the prefix `poll-` (rounds 1, 5, 9 and so on), the polls of the sagas that poll
  only for such a value: `examples.PollPrintJob` (`example-a`'s toy), `examples.PollBannerJob` (`example-b`'s toy),
  `stock.PollSupplier` (`example-b`'s SKU), `payments.PollGateway` and `shipping.PollCarrier` (the story customers)
  and `billing.PollInvoice` (`example-e`'s invoice of a `poll-` customer);
- **with traffic once an order is cancelled:** `orders.CancelOrder` and `stock.ReleaseStock` from round 2 of
  `example-a` (out of stock), `payments.RefundPayment` from its round 3 (declined). Orders are cancelled in the rounds
  where `r % 7` is 2, 3, 5 and 0 and refunded in 3, 5 and 0, so these types come back several times in every seven
  rounds and stay in the hubs' 5-minute window. Only the errors of `stock.ReserveStock`, the out-of-stock reservations
  of rounds 2, 9, 16 and so on, come once every seven rounds;
- **without traffic, because no round sends them:** `shipping.CancelShipment` (it would go out for an order cancelled
  after its shipment was requested; the schedule's orders end another way, so the tests make it), the five
  list queries (`orders.ListOrders`, `stock.ListStock`, `payments.ListPayments`, `shipping.ListShipments`,
  `billing.ListInvoices`), the five watch queries (`orders.WatchOrder`, `stock.WatchStockLevel`,
  `payments.WatchPayment`, `shipping.WatchShipment`, `billing.WatchInvoice`) and the shared
  `examples.OpenSubscriptions`. They show their traffic once you call their endpoints
  ([contracts/http.md](contracts/http.md)).

With `make up EXAMPLES_THROUGH_HUB=false` the services keep their libraries' default: a command, or a point query not
registered as shared, that a service sends to a type it handles itself is answered inside the service, without a hub,
and the hubs count none of it. So the types that only their owner sends (the five point queries, `orders.PlaceOrder`,
and the sagas' commands to their own service: `orders.ConfirmOrder`, `orders.CompleteOrder`, `orders.CancelOrder`,
`stock.Restock`, the partner sagas' submits and polls, `shipping.MarkDelivered`) show without traffic. The toy commands
and queries, and `stock.ReserveStock`, `payments.AuthorizePayment` and `shipping.CreateShipment`, keep their traffic,
since another service sends them too (the ring predecessor, the fulfilment saga); only their owner leaves the senders.

What appeared when, on one run with the default pace, counted from `make up` returning:

| After | What appeared |
|---|---|
| under 40 seconds | the first round of every service: the ring, each service's own toy and story command and point query, the shared queries, `examples.OrderFacts`, the four forward commands of the fulfilment saga and its own `orders.*` commands, the partner sagas' commands; on the Events page `orders.OrderPlaced`, `orders.OrderConfirmed`, `orders.OrderCompleted` and the events of every domain (stock reserved, low and restocked; payment requested, authorized and captured; shipment created, dispatched and delivered; the invoice requested, issued and the billing events) |
| about 1 minute | the first order cancelled for want of stock: `orders.OrderCancelled`, and traffic on `orders.CancelOrder` and `stock.ReleaseStock` |
| about 2 minutes | the first declined payment: `payments.PaymentDeclined`, `stock.StockReleased`, and traffic on `payments.RefundPayment` |
| about 4 minutes | the first order cancelled at its payment deadline, 20 seconds after it was placed: `payments.PaymentRefunded` |
| about 5 minutes | the first order never invoiced, cancelled 15 seconds after its shipment was dispatched: `shipping.ShipmentCancelled`, `billing.InvoiceVoided` |
| 4 to 5 minutes | the dead letters: one per `audit` processor after the first sixth round, five in every `audit` processor by 5 minutes |

The order story never makes `stock.RestockFailed` or `billing.InvoiceFailed` on its own: no round has a silent
supplier or invoicing authority. The tests make both. (`shipping.ShipmentCancelled` the schedule now makes, on the
never-invoiced order of every seventh round.)

The second hub's dashboard, <http://localhost:7011/>, has the same pages. The two hubs never talk to each other; each
dashboard also reads the other one from your browser and flags where they disagree.

The processor controls of the dashboard (pause, resume, reset, retry or discard a dead letter) need the hubs' write
token. `make up` writes a dev-only token to `infra/.secrets/hub-control/dashboard-write.token`; paste it into the
write-token card of the Processors or Dead letters page.

Grafana is at <http://localhost:3000/>, with anonymous access. The folder **Snodra** holds three dashboards: **Snodra /
Overview**, **Snodra / Server** and **Snodra / Messaging**. The hubs and the services export their metrics every
5 seconds, so the panels fill within seconds of the first round. Which services show event-processing series is
described in [The tests](#the-tests).

## The built-in schedule

After `make up` every example service sends its own traffic. Once a hub has confirmed its registration, each instance
runs **rounds**, one after the other, each after a random wait between `EXAMPLES_SCHEDULE_MIN` (30 seconds) and
`EXAMPLES_SCHEDULE_MAX` (1 minute). The values of round `r` are `<service>-<run>-r<r>`, for example
`example-b-3fa9c1-r7`, where `<run>` is six hexadecimal characters drawn when the process starts. A round runs eleven
steps, in this order, through the same code as the HTTP endpoints named in parentheses:

| # | Step | What it does |
|---|---|---|
| 1 | `story.command` | The service's own story command, as in the table below. |
| 2 | `story.query` | The service's own story query, as in the table below. |
| 3 | `toy.command` | The service's own toy command (`POST /toy/command`). On `example-a` and `example-b`, rounds 1, 2, 3 and 4 give the value the prefix `poll-`, `topic-`, none and `webhook-`, and so on, so the partner sagas run each way. |
| 4 | `toy.query` | The service's own toy query (`GET /toy/query`). |
| 5 | `ring.command` | The neighbour's toy command, through a hub (`POST /ring/command`). |
| 6 | `ring.query` | The neighbour's toy query, through a hub (`GET /ring/query`). |
| 7 | `inventory.scatter` | `examples.Inventory` as a scatter-gather to every instance of every service (`GET /scatter/inventory`). |
| 8 | `facts.scatter` | `examples.OrderFacts` of the round's order id `v`, as a scatter-gather to every instance of every service (`GET /scatter/order-facts`). |
| 9 | `rows.stream` | `examples.Rows`, 20 rows streamed by one instance of any service (`GET /stream/rows`). |
| 10 | `counter.subscribe` | A subscription to `examples.WatchCounter`, with one increment of its own (`GET /subscribe/counter`). |
| 11 | `audit.note` | An `examples.AuditNote` (`POST /audit/notes`). Every sixth round its text starts with `fail-`, and every running service parks it as a dead letter. |

The story steps build every id from `v`. `s` is the round's story value: `poll-<v>`, `topic-<v>`, `<v>` and
`webhook-<v>` in rounds 1, 2, 3 and 4, and so on, the same turn as the toy's:

| Service | `story.command` | `story.query` |
|---|---|---|
| `example-a` | Places the order `v` (`POST /orders`, quantity 1); its customer and SKU walk the outcomes below. | `GET /orders/<v>` |
| `example-b` | Reserves 85 of the fresh SKU `s` for the order `v` (`POST /stock/<s>/reserve`). The level falls from 100 to 15, at or under the low level of 20, so every round starts a restock saga, and the supplier answers by the SKU's prefix: on the webhook, on the reply topic or when polled. The SKU ends at 115. | `GET /stock/<s>` |
| `example-c` | Asks to authorize the payment `pay-<v>` of 10 for the customer `s` (`POST /payments`); the payment saga takes it to the gateway and it ends `AUTHORIZED`. | `GET /payments/pay-<v>` |
| `example-d` | Creates the shipment `ship-<v>` for the customer `s` (`POST /shipments`); the shipment saga takes it to the carrier, and it ends `DISPATCHED` — and then it waits for an invoice that never comes: `v` is an order nobody placed, so it is cancelled `NOT_INVOICED` 15 seconds after the dispatch. | `GET /shipments/ship-<v>` |
| `example-e` | Issues the invoice `inv-<v>` of 10 for the order `v`, customer `s`, SKU `widget` (`POST /invoices`); `v` is an order nobody placed, so the invoice is issued from its own values and issued by the authority within a second or two: a `webhook-`, `topic-` or unprefixed customer by the authority's answer, a `poll-` customer's by its poll (the invoice of an order that exists is issued instead by the reaction to its captured payment). | `GET /invoices/inv-<v>` |

`example-a`'s orders walk seven outcomes by the round's number `r`, so a few minutes after `make up` the dashboards show
every way an order can end. The SKU is `sku-<v>` unless the table says otherwise:

| `r % 7` | Customer | What happens | The order ends |
|---|---|---|---|
| 1 | `<v>` | stock reserved, payment authorized and captured, shipment dispatched and delivered, invoice issued | `COMPLETED` |
| 2 | `<v>`, SKU `out-<v>` | no stock: `stock.ReserveStock` fails; the compensation's `stock.ReleaseStock` finds nothing to release | `CANCELLED`, `OUT_OF_STOCK`, `stock.ReserveStock: FAILED` |
| 3 | `declined-<v>` | the gateway declines the payment; the stock is released | `CANCELLED`, `PAYMENT_DECLINED`, `DECLINED` |
| 4 | `poll-<v>` | the gateway and the carrier answer late (5 seconds), and the order completes all the same | `COMPLETED` |
| 5 | `silent-<v>` | the gateway never answers; the payment deadline (20 seconds) cancels the order, the payment is refunded and the stock released | `CANCELLED`, `PAYMENT_TIMEOUT` |
| 6 | `<v>` | as round 1 | `COMPLETED` |
| 0 | `noinvoice-<v>` | the invoice is never submitted, so the shipment dispatched for the order waits and is cancelled at its invoice deadline (15 seconds): the payment is refunded, the stock released, the pending invoice voided | `CANCELLED`, `SHIPMENT_CANCELLED`, `NOT_INVOICED` |

Every `r % 6 == 0` round's audit note is the one that fails (`fail-<v>`); no round uses a `crash-` value or a
`nocapture-` customer, so no order of the schedule ends `STEP_FAILED`. The list and watch queries of the five domains
are sent only by their HTTP
endpoints, which the tests call and you can call too ([contracts/http.md, The story](contracts/http.md#the-story)).

A failed step does not stop the round. Each round logs one line, `schedule round=<r> outcome=<ok|failed> failed=<steps>`,
and `GET /schedule` on each service answers its settings, the number of rounds run and the last round, step by step.
For example, with the default ports, `curl -s localhost:8092/schedule`.

Three variables set the schedule, the same for every service:

| Variable | Default | What it does |
|---|---|---|
| `EXAMPLES_SCHEDULE` | `on` | `on` or `off` |
| `EXAMPLES_SCHEDULE_MIN` | `30s` | the shortest wait before a round |
| `EXAMPLES_SCHEDULE_MAX` | `60s` | the longest wait before a round |

A duration is a whole number followed by `ms`, `s` or `m`. A wrong value, or a minimum above the maximum, stops the
service at startup with one line naming the variable. To change the pace, pass them to make, for example
`make up EXAMPLES_SCHEDULE_MIN=5s EXAMPLES_SCHEDULE_MAX=10s`. `make quiet` starts the sandbox with the schedule off.

The full description is in [contracts/http.md, GET /schedule](contracts/http.md#get-schedule).

## The commands

| Command | What it does |
|---|---|
| `make up` | Generates the dev-only secrets, builds the images, starts the sandbox with the schedule on, waits until it is healthy and prints the addresses. |
| `make quiet` | The same, with the schedule off: the services send nothing on their own. |
| `make scale SERVICE=<name> N=<n>` | Runs `n` instances of one example service, for example `make scale SERVICE=example-c N=2`. Each instance runs its own schedule. A fixed host port can belong to one container only, so under `make scale` Docker picks the host ports of all five example services: `make ps` shows them. `make up` or `make quiet` afterwards brings back one instance of each on the usual ports. `make scale` after `make quiet` brings the schedule back, unless you give it `EXAMPLES_SCHEDULE=off`. The postcard and banner outcomes (`GET /postcards/{jobId}`, `GET /banners/{jobId}`) are kept in memory by the instance that handled the event; with several instances, ask each. The order story's state (orders, stock, payments, shipments, invoices and their facts) is in memory and per instance too: an order's state may sit on another instance than the one you ask, so ask each instance, or ask them all at once with `GET /scatter/order-facts?orderId=<id>`. Every request goes through a hub (`make scale` keeps the sandbox's `EXAMPLES_THROUGH_HUB`): a command with a routing key (the story's) reaches the instance of its key, through either hub; a command without one (`/toy/command`, `/ring/command`) reaches whichever instance the hub picks among those that can take it, as an unkeyed request; and a point query (`GET /orders/{orderId}`, `/stock/{sku}`, `/payments/{paymentId}`, `/shipments/{shipmentId}`, `/invoices/{invoiceId}`, `/toy/query`) reaches any instance, so it may answer 404, an initial level or a count of 0 from an instance that does not hold the record, and a round's `story.query` may then fail. |
| `make down` | Removes the sandbox's containers, volumes and networks, and nothing else. |
| `make test` | Runs the tests under `make quiet`, then runs `make up` again if the schedule was on. |
| `make test-all` | The same, with the disruptive tests too (they scale and recreate containers). |
| `make test-clean` | Checks that `make down` leaves nothing behind. It brings the sandbox down. |
| `make logs [SERVICE=<name>]` | Follows the logs of the sandbox, or of one of its services. |
| `make ps` | Lists the sandbox's containers. |
| `make help` | Lists these commands. |

The Makefile names the compose project `snodra-examples` unless `PROJECT=<name>` is given; the containers are
`<project>-<service>-<n>`, and `make test`/`test-all`/`test-clean` pass that project to the suite through
`COMPOSE_PROJECT_NAME`, so an isolated run does not touch the default project.

## How the services talk to each other

Each service owns one toy and sends its neighbour's toy through a hub, in a ring: `example-a` → `example-b` →
`example-c` → `example-d` → `example-e` → `example-a`. All five serve the five shared queries. Every service is connected
to both hubs, and every request between services goes through one of them. In the sandbox a request a service sends to
a type it handles itself goes through a hub too: `infra/compose.yaml` turns on, for each service, its library's setting
to send every command and query through a hub (`EXAMPLES_THROUGH_HUB`, `true` by default), so the hubs count every
request and the dashboards show the traffic of every type that is sent. With the libraries' default, off, a command, or
a point query not registered as shared, that a service sends to a type it handles itself is answered inside the service
by its own handler, without a hub; a shared, streaming or subscription query goes through a hub even then. Every service
publishes its events to the Kafka topic `snodra.events` and consumes the events of all five. All five run a saga that
has `fake-partner` print, stock, authorize, ship or invoice something; the partner answers on the service's webhook, on
the service's reply topic, or when it is polled. The order story is in [its own diagrams](#the-order-story) below.

```mermaid
flowchart LR
    A["example-a<br/>Kotlin"]
    B["example-b<br/>Rust"]
    C["example-c<br/>Go"]
    D["example-d<br/>Python"]
    E["example-e<br/>TypeScript"]
    H1["hub<br/>Snodra Server"]
    H2["hub-2<br/>Snodra Server"]
    SQ["Shared queries, served by all five:<br/>examples.Inventory<br/>examples.Rows<br/>examples.WatchCounter<br/>examples.OpenSubscriptions<br/>examples.OrderFacts"]
    K[("Kafka<br/>snodra.events")]
    ALL["Every service consumes:<br/>the six toy events and the nineteen story events in its default processor<br/>examples.AuditNote in its audit processor<br/>its own sagas' events in default"]
    P["fake-partner<br/>printer, supplier,<br/>payment gateway, carrier,<br/>invoicing/tax authority"]
    PT[("Kafka<br/>partner.example-a.events<br/>partner.example-b.events<br/>partner.example-c.events<br/>partner.example-d.events<br/>partner.example-e.events")]

    A -->|"examples.Shout<br/>examples.Reverse"| B
    B -->|"examples.RollDice<br/>examples.CountRolls"| C
    C -->|"examples.FlipCoin<br/>examples.CountFlips"| D
    D -->|"examples.CheckPalindrome<br/>examples.CountPalindromes"| E
    E -->|"examples.SendGreeting<br/>examples.CountGreetings"| A

    A -.- H1
    B -.- H1
    C -.- H1
    D -.- H1
    E -.- H1
    A -.- H2
    B -.- H2
    C -.- H2
    D -.- H2
    E -.- H2
    H1 -.- SQ
    H2 -.- SQ

    A -->|"examples.GreetingDelivered<br/>examples.PostcardPrinted<br/>examples.PostcardFailed<br/>examples.AuditNote"| K
    B -->|"examples.TextShouted<br/>examples.TextReversed<br/>examples.BannerPrinted<br/>examples.BannerFailed<br/>examples.AuditNote"| K
    C -->|"examples.DiceRolled<br/>examples.AuditNote"| K
    D -->|"examples.CoinFlipped<br/>examples.AuditNote"| K
    E -->|"examples.PalindromeChecked<br/>billing.InvoiceIssued<br/>billing.InvoiceVoided<br/>billing.CreditNoteIssued<br/>examples.AuditNote"| K
    K --> ALL

    A -->|"examples.PrintPostcard: POST /jobs<br/>examples.PollPrintJob: GET /jobs"| P
    B -->|"examples.PrintBanner: POST /jobs<br/>examples.PollBannerJob: GET /jobs"| P
    C -->|"payments.SubmitToGateway: POST /jobs<br/>payments.PollGateway: GET /jobs"| P
    D -->|"shipping.RequestLabel: POST /jobs<br/>shipping.PollCarrier: GET /jobs"| P
    E -->|"billing.SubmitInvoice: POST /jobs<br/>billing.PollInvoice: GET /jobs"| P
    P -->|"POST /printer/webhook"| A
    P -->|"POST /printer/webhook"| B
    P -->|"POST /partner/webhook"| C
    P -->|"POST /partner/webhook"| D
    P -->|"POST /partner/webhook"| E
    P --> PT
    PT --> A
    PT --> B
    PT --> C
    PT --> D
    PT --> E
```

The solid arrows between the services are the ring: the sender sends the owner's toy command and query by wire name,
through one of the hubs (the dotted lines). The shared queries reach one instance of any service (a point query or a
stream) or every instance of every service (a scatter-gather, a subscription). The `…Printed` and `…Answered` events of
the sagas reach Kafka when they come from a poll; a notification on the webhook or on the reply topic is handed by the
library to the service's own handlers.

### The order story

`example-a`'s fulfilment saga sends the other services their commands by wire name, through one of the hubs,
each with the order id as routing key; every service publishes its domain's events to `snodra.events`, and all five
consume all nineteen. Four partner sagas talk to `fake-partner`, each in one role:

- **supplier**, for `example-b`'s restock saga `stock.Restocking`: the partner answers on `example-b`'s webhook, on its
  reply topic `partner.example-b.events`, or when polled, by the SKU's prefix;
- **payment gateway**, for `example-c`'s payment saga `payments.Payment`: the partner answers on `example-c`'s
  webhook, on its reply topic `partner.example-c.events`, or when polled, by the customer's prefix;
- **carrier**, for `example-d`'s shipment saga `shipping.Shipment`: the partner answers on `example-d`'s webhook, on
  its reply topic `partner.example-d.events`, or when polled, by the customer's prefix;
- **invoicing/tax authority**, for `example-e`'s invoicing saga `billing.Invoicing`: the partner answers on
  `example-e`'s webhook, on its reply topic `partner.example-e.events`, or when polled, by the customer's prefix.

```mermaid
flowchart LR
    A["example-a<br/>orders<br/>saga orders.Fulfilment"]
    B["example-b<br/>stock<br/>saga stock.Restocking"]
    C["example-c<br/>payments<br/>saga payments.Payment"]
    D["example-d<br/>shipping<br/>saga shipping.Shipment"]
    E["example-e<br/>billing<br/>saga billing.Invoicing"]
    K[("Kafka<br/>snodra.events")]
    ALL["Every service consumes<br/>the nineteen story events<br/>in its default processor"]
    P["fake-partner"]
    PT[("Kafka<br/>partner.example-a.events<br/>partner.example-b.events<br/>partner.example-c.events<br/>partner.example-d.events<br/>partner.example-e.events")]

    A -->|"stock.ReserveStock<br/>stock.ReleaseStock"| B
    A -->|"payments.AuthorizePayment<br/>payments.CapturePayment<br/>payments.RefundPayment"| C
    A -->|"shipping.CreateShipment<br/>shipping.CancelShipment"| D

    A -->|"orders.OrderPlaced<br/>orders.OrderConfirmed<br/>orders.OrderCancelled<br/>orders.OrderCompleted"| K
    B -->|"stock.StockReserved<br/>stock.StockReleased<br/>stock.StockRestocked<br/>stock.StockLow"| K
    C -->|"payments.PaymentAuthorized<br/>payments.PaymentDeclined<br/>payments.PaymentCaptured<br/>payments.PaymentRefunded"| K
    D -->|"shipping.ShipmentCreated<br/>shipping.ShipmentDispatched<br/>shipping.ShipmentDelivered<br/>shipping.ShipmentCancelled"| K
    E -->|"billing.InvoiceIssued<br/>billing.InvoiceVoided<br/>billing.CreditNoteIssued"| K
    K --> ALL

    B -->|"supplier<br/>stock.OrderFromSupplier: POST /jobs<br/>stock.PollSupplier: GET /jobs"| P
    C -->|"payment gateway<br/>payments.SubmitToGateway: POST /jobs<br/>payments.PollGateway: GET /jobs"| P
    D -->|"carrier<br/>shipping.RequestLabel: POST /jobs<br/>shipping.PollCarrier: GET /jobs"| P
    E -->|"invoicing/tax authority<br/>billing.SubmitInvoice: POST /jobs<br/>billing.PollInvoice: GET /jobs"| P
    P -->|"POST /printer/webhook"| B
    P -->|"POST /partner/webhook"| C
    P -->|"POST /partner/webhook"| D
    P -->|"POST /partner/webhook"| E
    P --> PT
    PT --> B
    PT --> C
    PT --> D
    PT --> E
```

The arrows from `example-a` are the fulfilment saga's commands, through one of the hubs; the ones that undo a step
(`stock.ReleaseStock`, `payments.RefundPayment`, `shipping.CancelShipment`) go out when an order is cancelled. The
story crosses the services besides: `example-e` reacts to a captured payment by issuing the order's invoice (it asks
`orders.GetOrder` and `payments.GetPayment` first), `example-d`'s shipment saga waits for `billing.InvoiceIssued`
before it delivers, and `example-a`'s `GET /orders/{id}` asks `billing.GetInvoice` for the order's invoice number.
The
saga's own commands to `example-a` (`orders.ConfirmOrder`, `orders.CompleteOrder`, `orders.CancelOrder`) and each
partner saga's commands to its own service go through a hub too in the sandbox, with the same routing key, and come
back to the same service (with the libraries' default they are answered inside the service).

One order that completes, as `example-a`'s schedule places it in round 1 (customer `v`, SKU `sku-<v>`, quantity 1).
Every event also reaches the `default` processor of every service; the arrows from Kafka show only the main
reactions. On the sandbox this order took about 12 seconds from `orders.OrderPlaced` to `orders.OrderCompleted`:

```mermaid
sequenceDiagram
    autonumber
    participant A as example-a
    participant H as hub or hub-2
    participant B as example-b
    participant C as example-c
    participant D as example-d
    participant E as example-e
    participant K as Kafka
    participant P as fake-partner

    A->>H: orders.PlaceOrder
    H->>A: orders.PlaceOrder, to example-a itself
    A->>K: orders.OrderPlaced, the fulfilment saga starts
    A->>H: stock.ReserveStock
    H->>B: stock.ReserveStock
    B-->>A: reserved, level 99, through the hub
    B->>K: stock.StockReserved
    K->>A: stock.StockReserved, to the saga
    A->>H: payments.AuthorizePayment pay-v
    H->>C: payments.AuthorizePayment
    C-->>A: PENDING, through the hub
    C->>K: payments.PaymentRequested, the payment saga starts
    C->>P: POST /jobs, as the payment gateway, with its reply targets
    P->>C: 1 second later, POST /partner/webhook, signed
    C->>K: payments.PaymentAuthorized
    K->>A: payments.PaymentAuthorized, to the saga
    A->>H: shipping.CreateShipment ship-v
    H->>D: shipping.CreateShipment
    D-->>A: CREATED, through the hub
    D->>K: shipping.ShipmentCreated, the shipment saga starts
    K->>A: shipping.ShipmentCreated, to the saga
    A->>H: payments.CapturePayment
    H->>C: payments.CapturePayment
    C-->>A: CAPTURED, through the hub
    C->>K: payments.PaymentCaptured
    K->>A: payments.PaymentCaptured, to the saga
    A->>H: orders.ConfirmOrder
    H->>A: orders.ConfirmOrder, which publishes orders.OrderConfirmed
    K->>E: payments.PaymentCaptured, the invoicing saga starts
    E->>H: orders.GetOrder, payments.GetPayment
    H->>A: orders.GetOrder
    H->>C: payments.GetPayment
    E->>P: POST /jobs, as the invoicing authority, with its reply targets
    P->>E: 1 second later, POST /partner/webhook, signed
    E->>K: billing.InvoiceIssued
    K->>D: billing.InvoiceIssued, to the shipment saga
    D->>P: POST /jobs, as the carrier, with its reply targets
    P->>D: 1 second later, POST /partner/webhook, signed
    D->>K: shipping.ShipmentDispatched
    D->>H: 3 seconds later, shipping.MarkDelivered
    H->>D: shipping.MarkDelivered
    D->>K: shipping.ShipmentDelivered
    K->>A: shipping.ShipmentDelivered, to the saga
    A->>H: orders.CompleteOrder, and the saga ends
    H->>A: orders.CompleteOrder, which publishes orders.OrderCompleted
    K->>B: orders.OrderCompleted, the reservation is committed
```

A failed step goes the other way: `orders.CancelOrder` cancels the order, and on `orders.OrderCancelled` the saga sends
`shipping.CancelShipment` (when a shipment was requested), `payments.RefundPayment` (when a payment was requested) and
`stock.ReleaseStock`, in that order. A shipment that was dispatched before the invoice is issued waits for it
(`INVOICE_DEADLINE`, 15 seconds) and its own cancellation — the order ends `CANCELLED` with `SHIPMENT_CANCELLED` and
detail `NOT_INVOICED` — is one more way the story fails. The outcomes by prefix are in
[contracts/messages.md, Outcomes by prefix](contracts/messages.md#outcomes-by-prefix), the saga step by step in
[The story's sagas](contracts/messages.md#the-storys-sagas).

**When the owner of a step is not running**, the order is held, not failed at once: the fulfilment saga's relay keeps
retrying the command, and the commands the saga records after it wait behind it. When the owner comes back, they go
out in the order recorded. An order whose `stock.ReserveStock` or `payments.AuthorizePayment` is still held when its
20-second payment deadline falls due ends `CANCELLED` with `PAYMENT_TIMEOUT` once the held command has gone through or
been given up (a held `payments.AuthorizePayment` whose owner comes back goes through first, so the payment is recorded
and then refunded); a command held after the payment was authorized (`shipping.CreateShipment`,
`payments.CapturePayment`) lets the story go on when its owner is back in time, and otherwise the order ends
`CANCELLED` with `STEP_FAILED` and `<command>: EXHAUSTED` when the relay gives up. A held capture keeps the saga live
even when the shipment is delivered meanwhile
([contracts/messages.md](contracts/messages.md#the-storys-sagas), the paragraph after the `orders.Fulfilment` table).
In the sandbox the sagas' commands to their own service (`orders.ConfirmOrder`, `orders.CompleteOrder`,
`orders.CancelOrder`, and the partner sagas' commands) go through a hub too, so the same relay rules apply to them:
while no hub answers for the service (both hubs stopped, or the service reconnecting after a restart), they are retried
on the relay's backoff and what the saga records after them waits behind them, instead of being answered at once inside
the service. Being requests through a hub, they are also subject to the hub's request timeout, which an in-process
answer is not.

### One round of the schedule

One round of the schedule on `example-a`, round 4 (so the toy value has the prefix `webhook-` and the order's customer
the prefix `poll-`):

```mermaid
sequenceDiagram
    autonumber
    participant A as example-a
    participant H as hub or hub-2
    participant B as example-b
    participant ALL as all five services
    participant K as Kafka
    participant P as fake-partner

    Note over A: round 4, v is example-a-3fa9c1-r4
    A->>H: orders.PlaceOrder v for the customer poll-v
    H->>A: orders.PlaceOrder, to example-a itself
    A->>K: orders.OrderPlaced, and the fulfilment saga starts, as above
    A->>H: orders.GetOrder v
    H->>A: orders.GetOrder, to example-a itself
    A->>H: examples.SendGreeting webhook-example-a-3fa9c1-r4
    H->>A: examples.SendGreeting, to example-a itself
    A->>K: examples.GreetingDelivered
    K->>ALL: to every default processor
    A->>H: examples.CountGreetings
    H->>A: examples.CountGreetings, to example-a itself
    A->>H: examples.Shout example-a-3fa9c1-r4
    H->>B: examples.Shout
    B-->>A: Shouted, through the hub
    B->>K: examples.TextShouted, and the banner saga of example-b starts
    A->>H: examples.Reverse
    H->>B: examples.Reverse
    B-->>A: Reversed, through the hub
    A->>H: examples.Inventory as a scatter-gather
    H->>ALL: to every instance
    ALL-->>A: one InventoryLevel from each, through the hub
    A->>H: examples.OrderFacts of the order v, as a scatter-gather
    H->>ALL: to every instance
    ALL-->>A: what each knows of the order, through the hub
    A->>H: examples.Rows, count 20
    H->>ALL: to one instance of any service
    ALL-->>A: rows 1 to 20, through the hub
    A->>H: examples.WatchCounter, then an increment of its own counter
    H-->>A: the initial Counter, then the update of that increment
    A->>K: examples.AuditNote, key v
    K->>ALL: to every audit processor
    Note over A,P: meanwhile, the postcard saga started by the greeting
    A->>P: POST /jobs, from the handler of examples.PrintPostcard
    P-->>A: 200 ACCEPTED
    P->>A: one second later, POST /printer/webhook, signed
    Note over A: examples.PostcardPrinted ends the saga
```

## The services

| Service | Language | Library | Event store | Message store | Owns | Host port |
|---|---|---|---|---|---|---|
| [`example-a`](example-a/README.md) | Kotlin, Spring Boot | `com.damoreira.snodra:snodra-messaging` 0.14.0 | Kafka | MongoDB, database `example-a` | the greetings toy, the postcard saga, the orders, the fulfilment saga | 8091 |
| [`example-b`](example-b/README.md) | Rust, axum | `snodra-messaging` 0.18.2 | Kafka | PostgreSQL, database `example_b` | the shout toy, the banner saga, the stock, the restock saga | 8092 |
| [`example-c`](example-c/README.md) | Go, `net/http` | `github.com/snodra/snodra-messaging-go` v0.25.1 | Kafka | PostgreSQL, database `example_c` | the dice toy, the payments, the payment saga | 8093 |
| [`example-d`](example-d/README.md) | Python, FastAPI | `snodra-messaging` 0.23.1 | Kafka | MongoDB, database `example-d` | the coin toy, the shipments, the shipment saga | 8094 |
| [`example-e`](example-e/README.md) | TypeScript, `node:http` | `snodra-messaging` 0.6.0 | Kafka | MySQL, database `example_e` | the palindrome toy, the invoices, the invoicing saga | 8096 |
| `fake-partner` | Kotlin, Spring Boot | none: not a Snodra service | none | none | the fake partner: printer, supplier, payment gateway, carrier, invoicing/tax authority | 8095 |

Every example service:

- serves the HTTP API of [contracts/http.md](contracts/http.md) on port 8080 in its container;
- is connected to both hubs (`SNODRA_SERVER_ADDRESS=static://hub:7000,hub-2:7000`), and sends every command and query
  through one of them, its own types' too (`EXAMPLES_THROUGH_HUB`, [The parameters](#the-parameters));
- handles its own toy command and query and publishes its toy's event;
- sends its neighbour's toy command and query by wire name, and its own toy to itself, through a hub in the sandbox
  (with its library's default, the command and the query, a point query not registered as shared, would be answered
  in-process by its own handler, without a hub);
- handles the five shared queries, `examples.Inventory`, `examples.Rows`, `examples.WatchCounter`,
  `examples.OpenSubscriptions` and `examples.OrderFacts`, and sends them as a point query, a scatter-gather, a stream
  or a subscription, always through a hub (a shared query goes through a hub even when the service handles it);
- owns one domain of the order story: its commands, a point query, a streaming query and a subscription query, which
  only it handles, and its events; it sends them to itself from its HTTP endpoints, every one through a hub in the
  sandbox (with its library's default the commands and the point query would be answered in-process, the streaming and
  subscription queries would still cross a hub);
- runs one saga of the story, which sends its commands with the order id as routing key (the restock saga, which
  belongs to no order, with the SKU);
- publishes `examples.AuditNote` from `POST /audit/notes`;
- consumes the six toy events and the nineteen story events of all five services in its `default` processor (Kafka
  consumer group `<service>.default`) and every service's `examples.AuditNote` in its `audit` processor (consumer group
  `<service>.audit`), which has a second handler that a replay does not run and a reset handler;
- exports its metrics to Grafana over OTLP every 5 seconds;
- runs the built-in schedule.

Its state is in memory (counts, counters, the events seen, the audit lists, and the order story's orders, stock,
payments, shipments, invoices and the facts of each order), except what its library keeps in its message store: the
outbox, the processed events, the dead letters and the sagas. **The story's state is per instance**: it is lost on restart, and
with several instances of a service (`make scale`) an order's state may sit on another instance than the one you ask,
so ask each instance, or all of them at once with `GET /scatter/order-facts`. In the sandbox every command carries a
routing key (the order id, or the id it has) and reaches, through either hub, the instance that key belongs to, but a
point query such as `GET /orders/{orderId}` reaches any instance: with several instances it may answer 404, or another
instance's stock level, even right after a command of the same id succeeded, and a schedule round's `story.query` may
then fail. No test runs the story on more than one instance of a service.

In the tables below, **handles** means the service serves the command or query, **sends** that it sends it (and to
whom), **publishes** that it publishes the event, and **consumes** that one of its processors handles the event.

### example-a

The Kotlin service: a Spring Boot application on `com.damoreira.snodra:snodra-messaging` 0.14.0 from Maven Central,
with the Kafka event store (`snodra-messaging-kafka`) and the MongoDB message store (`snodra-messaging-mongo`). Host
port 8091 (`EXAMPLE_A_PORT`). Its neighbour is `example-b`. Details: [example-a/README.md](example-a/README.md).

| Type | Kind | What example-a does with it |
|---|---|---|
| `examples.SendGreeting` | command | **handles** it: counts one greeting for `name`, publishes `examples.GreetingDelivered`, replies `{id, name}`. **Sends** it to itself (`/toy/command`). `example-e` sends it through the ring. |
| `examples.CountGreetings` | query | **handles** it: the count of greetings for `name` on this instance. **Sends** it to itself (`/toy/query`). `example-e` sends it through the ring. |
| `examples.Shout` | command | **sends** it to `example-b` (`/ring/command`). |
| `examples.Reverse` | query | **sends** it to `example-b` (`/ring/query`). |
| `examples.Inventory` | shared query | **handles** it (a count of 7); **sends** it to any instance (`/inventory`) and to every instance (`/scatter/inventory`). |
| `examples.Rows` | shared streaming query | **handles** it; **sends** it to one instance of any service (`/stream/rows`). |
| `examples.WatchCounter` | shared subscription query | **handles** it; **sends** it as a subscription (`/subscribe/counter`). |
| `examples.OpenSubscriptions` | shared query | **handles** it; **sends** it to every instance (`/subscribe/open`). |
| `examples.PrintPostcard` | command | **handles** it: submits the postcard to `fake-partner` (`POST /jobs`, with an idempotency key). **Sends** it from its postcard saga. |
| `examples.PollPrintJob` | command | **handles** it: asks `fake-partner` about the job (`GET /jobs/{jobId}`) and publishes `examples.PostcardPrinted` when it is done. **Sends** it from its postcard saga. |
| `examples.GreetingDelivered` | event | **publishes** it (keyed by `name`); **consumes** it in `default`; it starts the postcard saga. |
| `examples.TextShouted`, `examples.TextReversed`, `examples.DiceRolled`, `examples.CoinFlipped`, `examples.PalindromeChecked` | event | **consumes** them in `default`. |
| `examples.AuditNote` | event | **publishes** it (`POST /audit/notes`); **consumes** every service's notes in `audit`. |
| `examples.PostcardPrinted` | event | **publishes** it from the poll handler; a notification on the webhook or the reply topic becomes it through the external source `partner`. **Consumes** it in `default` (the outcome for `GET /postcards/{jobId}`); it ends the saga. |
| `examples.PostcardFailed` | event | **publishes** it from the saga (keyed by `name`); **consumes** it in `default`. |
| `orders.PlaceOrder` | command | **handles** it: records the order `PLACED` with `amount` = quantity × 10 and publishes `orders.OrderPlaced`. **Sends** it to itself (`POST /orders`). |
| `orders.CancelOrder` | command | **handles** it: a `PLACED` or `CONFIRMED` order becomes `CANCELLED` with a `reason` and a `detail`, and `orders.OrderCancelled` is published. **Sends** it to itself from the fulfilment saga and from `POST /orders/{orderId}/cancel` (reason `REQUESTED`). |
| `orders.ConfirmOrder`, `orders.CompleteOrder` | command | **handles** them: `PLACED` → `CONFIRMED`, `CONFIRMED` → `COMPLETED`, each publishing its event. **Sends** them to itself from the fulfilment saga. |
| `orders.GetOrder`, `orders.ListOrders`, `orders.WatchOrder` | query, streaming query, subscription query | **handles** them; **sends** them to itself (`GET /orders/{orderId}`, `GET /orders`, `GET /orders/{orderId}/watch`). |
| `stock.ReserveStock`, `stock.ReleaseStock` | command | **sends** them to `example-b` from the fulfilment saga. |
| `payments.AuthorizePayment`, `payments.CapturePayment`, `payments.RefundPayment` | command | **sends** them to `example-c` from the fulfilment saga. |
| `shipping.CreateShipment`, `shipping.CancelShipment` | command | **sends** them to `example-d` from the fulfilment saga. |
| `billing.GetInvoice` | query | **sends** it to `example-e` (`GET /orders/{orderId}` asks it for the order's invoice fields). |
| `examples.OrderFacts` | shared query | **handles** it: the order's status and the `orders.*` events published for it; **sends** it to every instance (`/scatter/order-facts`). |
| `orders.OrderPlaced`, `orders.OrderConfirmed`, `orders.OrderCancelled`, `orders.OrderCompleted` | event | **publishes** them (keyed by `orderId`); **consumes** them in `default`; `orders.OrderPlaced` starts the fulfilment saga. |
| the fifteen story events of `example-b`, `example-c`, `example-d` and `example-e` | event | **consumes** them in `default`; the fulfilment saga acts on `stock.StockReserved`, `payments.PaymentAuthorized`, `payments.PaymentDeclined`, `payments.PaymentCaptured`, `shipping.ShipmentCreated`, `shipping.ShipmentCancelled` and `shipping.ShipmentDelivered`, `shipping.ShipmentDispatched`, `payments.PaymentRefunded` and `stock.StockReleased` set the order's flags, and the three billing events set its invoice fields: `billing.InvoiceIssued` marks it invoiced with its `number`, `billing.InvoiceVoided` its invoice status `VOIDED`, `billing.CreditNoteIssued` `CREDITED` with the credit note's id. |

- **Processors:** `default`: the six toy events, `examples.PostcardPrinted`, `examples.PostcardFailed`, the nineteen
  story events and the library's `SagaCommandFailed` event. `audit`: `examples.AuditNote`.
- **Saga `examples.Postcard`:** starts on every `examples.GreetingDelivered` (the job id is the greeting's `id`), sends
  `examples.PrintPostcard`, sends `examples.PollPrintJob` every 2 seconds for a name starting with `poll-`, and gives
  the partner 30 seconds. `examples.PostcardPrinted` ends it; otherwise it publishes `examples.PostcardFailed` with the
  reason `TIMEOUT`, or the reason of a command that failed for good, such as `UNKNOWN_OUTCOME`.
- **Saga `orders.Fulfilment`:** starts on every `orders.OrderPlaced`, associated by `orderId`. It reserves the stock,
  asks for the payment, and gives it 20 seconds (`payment-deadline`); once the payment is authorized it creates the
  shipment, captures the payment when the shipment is created, and confirms the order when the payment is captured;
  once the payment is captured and the shipment delivered, in either order, it completes the order and ends. A
  declined payment, the deadline, a cancelled shipment (a shipment that waited for an invoice past its deadline
  included) or a command that failed for good sends `orders.CancelOrder`; on `orders.OrderCancelled` it sends
  `shipping.CancelShipment`, `payments.RefundPayment` and `stock.ReleaseStock`
  (each only when there is something to undo, the release always) and ends. A step whose owner is not running holds
  the order rather than failing it (see [The order story](#the-order-story)).
- **External source `partner`:** the reply topic `partner.example-a.events` and the webhook `POST /printer/webhook`,
  de-duplicated by `deliveryId`.
- **Its own endpoints:** `POST /printer/webhook`, `GET /postcards/{jobId}` and the orders: `POST /orders`,
  `POST /orders/{orderId}/cancel`, `GET /orders/{orderId}`, `GET /orders`, `GET /orders/{orderId}/watch`.

### example-b

The Rust service: a binary on the crate `snodra-messaging` 0.18.2 from crates.io, with the Kafka event store
(`snodra-messaging-kafka`), the SQL message store on PostgreSQL (`snodra-messaging-sqlx`, feature `postgres`) and an
HTTP API on axum. Host port 8092 (`EXAMPLE_B_PORT`). Its neighbour is `example-c`. Details:
[example-b/README.md](example-b/README.md).

| Type | Kind | What example-b does with it |
|---|---|---|
| `examples.Shout` | command | **handles** it: replies the text in upper case and publishes `examples.TextShouted`. **Sends** it to itself (`/toy/command`). `example-a` sends it through the ring. |
| `examples.Reverse` | query | **handles** it: replies the text reversed and publishes `examples.TextReversed`. **Sends** it to itself (`/toy/query`). `example-a` sends it through the ring. |
| `examples.RollDice` | command | **sends** it to `example-c` (`/ring/command`). |
| `examples.CountRolls` | query | **sends** it to `example-c` (`/ring/query`). |
| `examples.Inventory` | shared query | **handles** it (a count of 3); **sends** it to any instance and to every instance. |
| `examples.Rows` | shared streaming query | **handles** it; **sends** it to one instance of any service. |
| `examples.WatchCounter` | shared subscription query | **handles** it; **sends** it as a subscription. |
| `examples.OpenSubscriptions` | shared query | **handles** it; **sends** it to every instance. |
| `examples.PrintBanner` | command | **handles** it with an idempotent handler whose calls the message store records: submits the banner to `fake-partner` (`POST /jobs`). **Sends** it from its banner saga. |
| `examples.PollBannerJob` | command | **handles** it: asks `fake-partner` about the job and publishes `examples.BannerPrinted` when it is done. **Sends** it from its banner saga. |
| `examples.TextShouted` | event | **publishes** it (keyed by the original text); **consumes** it in `default`; it starts the banner saga. |
| `examples.TextReversed` | event | **publishes** it (keyed by the original text); **consumes** it in `default`. |
| `examples.GreetingDelivered`, `examples.DiceRolled`, `examples.CoinFlipped`, `examples.PalindromeChecked` | event | **consumes** them in `default`. |
| `examples.AuditNote` | event | **publishes** it; **consumes** every service's notes in `audit`. |
| `examples.BannerPrinted` | event | **publishes** it from the poll handler; a notification on the webhook or the reply topic becomes it through the external source `partner`. **Consumes** it in `default` (the outcome for `GET /banners/{jobId}`); it ends the saga. |
| `examples.BannerFailed` | event | **publishes** it from the saga; **consumes** it in `default`. |
| `stock.ReserveStock` | command | **handles** it: takes `quantity` off the SKU's level (an SKU starts at 100, an `out-` SKU at 0) and publishes `stock.StockReserved`, then `stock.StockLow` when the level falls to 20 or less and no restock is ordered yet; more than the level fails the handler (out of stock: the caller gets `HANDLER_ERROR`). **Sends** it to itself (`POST /stock/{sku}/reserve`). `example-a`'s fulfilment saga sends it through a hub. |
| `stock.ReleaseStock` | command | **handles** it: gives a reservation back once and publishes `stock.StockReleased`. **Sends** it to itself (`POST /stock/{sku}/release`). `example-a`'s fulfilment saga sends it through a hub. |
| `stock.Restock` | command | **handles** it: adds to the level and publishes `stock.StockRestocked`. **Sends** it to itself from the restock saga (100) and from `POST /stock/{sku}/restock`. |
| `stock.GetStockLevel`, `stock.ListStock`, `stock.WatchStockLevel` | query, streaming query, subscription query | **handles** them; **sends** them to itself (`GET /stock/{sku}`, `GET /stock`, `GET /stock/{sku}/watch`). |
| `stock.OrderFromSupplier`, `stock.PollSupplier` | command | **handles** them with idempotent handlers: order the restock from `fake-partner` (`POST /jobs`), and ask about it (`GET /jobs/{jobId}`), publishing `stock.SupplierDelivered` when it is done. **Sends** them from the restock saga. |
| `examples.OrderFacts` | shared query | **handles** it: the status of the order's reservation and the stock events published for it; **sends** it to every instance (`/scatter/order-facts`). |
| `stock.StockReserved`, `stock.StockReleased` | event | **publishes** them (keyed by `orderId`); **consumes** them in `default`. |
| `stock.StockRestocked`, `stock.StockLow` | event | **publishes** them (keyed by `sku`); **consumes** them in `default`; `stock.StockLow` starts the restock saga. |
| `stock.SupplierDelivered` | event | **publishes** it from the poll handler; a notification on the webhook or the reply topic becomes it through the external source `partner`. **Consumes** it in `default`; it ends the restock saga. |
| `stock.RestockFailed` | event | **publishes** it from the restock saga; **consumes** it in `default`. |
| the fifteen story events of `example-a`, `example-c`, `example-d` and `example-e` | event | **consumes** them in `default`; `orders.OrderCancelled` releases the order's reservation and `orders.OrderCompleted` commits it. |

- **Processors:** `default`: the six toy events, `examples.BannerPrinted`, `examples.BannerFailed`, the nineteen story
  events, `stock.SupplierDelivered`, `stock.RestockFailed` and the library's `SagaCommandFailed` event. `audit`:
  `examples.AuditNote`.
- **Saga `examples.Banner`:** starts on every `examples.TextShouted`. The job id is `banner-` followed by the shouted
  text in lower case, so the partner reads its prefix; a text shouted again while its banner is in flight starts nothing
  new, and one shouted again after its banner ended is printed again. It sends `examples.PrintBanner`, sends
  `examples.PollBannerJob` every 2 seconds for a `poll-` text, and gives the partner 30 seconds.
  `examples.BannerPrinted` ends it; otherwise it publishes `examples.BannerFailed` with the reason `TIMEOUT` or the
  reason of a command that failed for good.
- **Saga `stock.Restocking`:** starts on every `stock.StockLow`; the job id is `restock-<restockId>` and the job's
  name is the SKU, so the supplier answers by the SKU's prefix. It sends `stock.OrderFromSupplier`, sends
  `stock.PollSupplier` every 2 seconds for a `poll-` SKU, and gives the supplier 30 seconds. On
  `stock.SupplierDelivered` it sends `stock.Restock` with 100 and ends (an `ORDERED` SKU becomes `DELIVERED`);
  otherwise it publishes `stock.RestockFailed` with the reason `TIMEOUT` or the reason of a command that
  failed for good, and the SKU's `restockStatus` becomes `FAILED`, as long as that restock is still the SKU's current
  ordered one.
- **External source `partner`:** the reply topic `partner.example-b.events` and the webhook `POST /printer/webhook`,
  de-duplicated by `deliveryId`, for both sagas: a notification of a `restock-` job becomes `stock.SupplierDelivered`,
  any other `examples.BannerPrinted`. So the restock takes the supplier's answer by webhook, by reply topic and by
  polling.
- **Its own endpoints:** `POST /printer/webhook`, `GET /banners/{jobId}` and the stock: `POST /stock/{sku}/reserve`,
  `POST /stock/{sku}/release`, `POST /stock/{sku}/restock`, `GET /stock/{sku}`, `GET /stock`, `GET /stock/{sku}/watch`.

### example-c

The Go service: a binary on the module `github.com/snodra/snodra-messaging-go` v0.25.1, with the Kafka event store
(`.../kafka`), the SQL message store on PostgreSQL (`.../sql`), the OpenTelemetry instrumentation
(`.../observability`) and an HTTP API on the standard library's `net/http`. Host port 8093 (`EXAMPLE_C_PORT`). Its
neighbour is `example-d`. Details: [example-c/README.md](example-c/README.md).

| Type | Kind | What example-c does with it |
|---|---|---|
| `examples.RollDice` | command | **handles** it: replies `value = len(player) % 6 + 1`, counts one roll for `player`, publishes `examples.DiceRolled`. **Sends** it to itself (`/toy/command`). `example-b` sends it through the ring. |
| `examples.CountRolls` | query | **handles** it: the count of rolls for `player` on this instance. **Sends** it to itself (`/toy/query`). `example-b` sends it through the ring. |
| `examples.FlipCoin` | command | **sends** it to `example-d` (`/ring/command`). |
| `examples.CountFlips` | query | **sends** it to `example-d` (`/ring/query`). |
| `examples.Inventory` | shared query | **handles** it (a count of 5); **sends** it to any instance and to every instance. |
| `examples.Rows` | shared streaming query | **handles** it; **sends** it to one instance of any service. |
| `examples.WatchCounter` | shared subscription query | **handles** it; **sends** it as a subscription. |
| `examples.OpenSubscriptions` | shared query | **handles** it; **sends** it to every instance. |
| `examples.DiceRolled` | event | **publishes** it (keyed by `player`); **consumes** it in `default`. |
| `examples.GreetingDelivered`, `examples.TextShouted`, `examples.TextReversed`, `examples.CoinFlipped`, `examples.PalindromeChecked` | event | **consumes** them in `default`. |
| `examples.AuditNote` | event | **publishes** it; **consumes** every service's notes in `audit`. |
| `payments.AuthorizePayment` | command | **handles** it: records the payment `PENDING` and publishes `payments.PaymentRequested`, which starts the payment saga. **Sends** it to itself (`POST /payments`). `example-a`'s fulfilment saga sends it through a hub. |
| `payments.CapturePayment` | command | **handles** it: an `AUTHORIZED` payment becomes `CAPTURED` and `payments.PaymentCaptured` is published; a `nocapture-` customer's capture fails the handler (the caller gets `HANDLER_ERROR`). **Sends** it to itself (`POST /payments/{paymentId}/capture`). `example-a`'s fulfilment saga sends it through a hub. |
| `payments.RefundPayment` | command | **handles** it: a `PENDING`, `AUTHORIZED` or `CAPTURED` payment becomes `REFUNDED` and `payments.PaymentRefunded` is published; it never fails. **Sends** it to itself (`POST /payments/{paymentId}/refund`). `example-a`'s fulfilment saga sends it through a hub. |
| `payments.GetPayment`, `payments.ListPayments`, `payments.WatchPayment` | query, streaming query, subscription query | **handles** them; **sends** them to itself (`GET /payments/{paymentId}`, `GET /payments`, `GET /payments/{paymentId}/watch`). |
| `payments.SubmitToGateway`, `payments.PollGateway` | command | **handles** them with idempotent handlers: submit the payment to `fake-partner` (`POST /jobs`, with this service's reply webhook and reply topic), and ask about a `poll-` job (`GET /jobs/{jobId}`), publishing `payments.GatewayAnswered` when it is done. **Sends** them from the payment saga. |
| `examples.OrderFacts` | shared query | **handles** it: the status of the order's payment and the payment events published for it; **sends** it to every instance (`/scatter/order-facts`). |
| `payments.PaymentAuthorized`, `payments.PaymentDeclined` | event | **publishes** them from the payment saga (keyed by `orderId`); **consumes** them in `default`. |
| `payments.PaymentCaptured`, `payments.PaymentRefunded` | event | **publishes** them from their command's handler (keyed by `orderId`); **consumes** them in `default`; `payments.PaymentRefunded` ends a payment saga still running. |
| `payments.PaymentRequested`, `payments.GatewayAnswered` | event | **publishes** them (keyed by `orderId` and by `paymentId`; a notification on the webhook or the reply topic becomes `payments.GatewayAnswered` inside the service); **consumes** them in `default`: the first starts the payment saga, the second ends it. |
| the fifteen story events of `example-a`, `example-b`, `example-d` and `example-e` | event | **consumes** them in `default`; `orders.OrderCancelled` and `shipping.ShipmentDelivered` set the payment's flags `orderCancelled` and `settled`. |

- **Processors:** `default`: the six toy events, the nineteen story events, `payments.PaymentRequested`,
  `payments.GatewayAnswered` and the library's `SagaCommandFailed` event. `audit`: `examples.AuditNote`.
- **Saga `payments.Payment`:** starts on every `payments.PaymentRequested`, associated by `paymentId`. It sends
  `payments.SubmitToGateway`, then `payments.PollGateway` every 2 seconds for a `poll-` customer only, and gives the
  gateway 30 seconds. On `payments.GatewayAnswered` it publishes `payments.PaymentDeclined` (reason `DECLINED`) for a
  `declined-` customer, else `payments.PaymentAuthorized`, and ends; at the deadline it publishes
  `payments.PaymentDeclined` with the reason `TIMEOUT`, and for a command that failed for good with that failure's
  name, such as `UNKNOWN_OUTCOME`.
- **External source `partner`:** the reply topic `partner.example-c.events` and the webhook `POST /partner/webhook`,
  de-duplicated by `deliveryId`: a notification becomes `payments.GatewayAnswered`. So the payment takes the gateway's
  answer by webhook, by reply topic and by polling.
- **Dead letters:** the Go library administers them in this instance (`App.DeadLetters`), so the service's
  `/audit/dead-letters` endpoints need no hub or write token. A list larger than 100 is returned whole.

### example-d

The Python service: a process on the PyPI distribution `snodra-messaging` 0.23.1 (the package `snodra`), with the
Kafka event store (`snodra-messaging-kafka`), the MongoDB message store (`snodra-messaging-mongo`), the OpenTelemetry
instrumentation (`snodra-messaging-observability`) and an HTTP API on FastAPI and uvicorn, on Python 3.13. Host port
8094 (`EXAMPLE_D_PORT`). Its neighbour is `example-e`. Details:
[example-d/README.md](example-d/README.md).

| Type | Kind | What example-d does with it |
|---|---|---|
| `examples.FlipCoin` | command | **handles** it: replies `heads` when `len(caller)` is even, else `tails`, counts one flip for `caller`, publishes `examples.CoinFlipped`. **Sends** it to itself (`/toy/command`). `example-c` sends it through the ring. |
| `examples.CountFlips` | query | **handles** it: the count of flips for `caller` on this instance. **Sends** it to itself (`/toy/query`). `example-c` sends it through the ring. |
| `examples.SendGreeting` | command | **sends** it to `example-a` (`/ring/command`). |
| `examples.CountGreetings` | query | **sends** it to `example-a` (`/ring/query`). |
| `examples.CheckPalindrome` | command | **sends** it to `example-e` (`/ring/command`). |
| `examples.CountPalindromes` | query | **sends** it to `example-e` (`/ring/query`). |
| `examples.Inventory` | shared query | **handles** it (a count of 9); **sends** it to any instance and to every instance. |
| `examples.Rows` | shared streaming query | **handles** it; **sends** it to one instance of any service. |
| `examples.WatchCounter` | shared subscription query | **handles** it; **sends** it as a subscription. |
| `examples.OpenSubscriptions` | shared query | **handles** it; **sends** it to every instance. |
| `examples.CoinFlipped` | event | **publishes** it (keyed by `caller`); **consumes** it in `default`. |
| `examples.GreetingDelivered`, `examples.TextShouted`, `examples.TextReversed`, `examples.DiceRolled`, `examples.PalindromeChecked` | event | **consumes** them in `default`. |
| `examples.AuditNote` | event | **publishes** it; **consumes** every service's notes in `audit`. |
| `shipping.CreateShipment` | command | **handles** it: records the shipment `CREATED` and publishes `shipping.ShipmentCreated`, which starts the shipment saga. **Sends** it to itself (`POST /shipments`). `example-a`'s fulfilment saga sends it through a hub. |
| `shipping.CancelShipment` | command | **handles** it: a `CREATED` or `DISPATCHED` shipment becomes `CANCELLED` (reason `REQUESTED`) and `shipping.ShipmentCancelled` is published; it never fails. **Sends** it to itself (`POST /shipments/{shipmentId}/cancel`). `example-a`'s fulfilment saga sends it through a hub. |
| `shipping.MarkDelivered` | command | **handles** it: a `DISPATCHED` shipment becomes `DELIVERED` and `shipping.ShipmentDelivered` is published. **Sends** it to itself from the shipment saga and from `POST /shipments/{shipmentId}/delivered`. |
| `shipping.GetShipment`, `shipping.ListShipments`, `shipping.WatchShipment` | query, streaming query, subscription query | **handles** them; **sends** them to itself (`GET /shipments/{shipmentId}`, `GET /shipments`, `GET /shipments/{shipmentId}/watch`). |
| `shipping.RequestLabel`, `shipping.PollCarrier` | command | **handles** them with idempotent handlers: ask `fake-partner` for a label (`POST /jobs`, with this service's reply webhook and reply topic), and ask about a `poll-` job (`GET /jobs/{jobId}`), publishing `shipping.LabelReady` when it is done. **Sends** them from the shipment saga. |
| `examples.OrderFacts` | shared query | **handles** it: the status of the order's shipment and the shipping events published for it; **sends** it to every instance (`/scatter/order-facts`). |
| `shipping.ShipmentCreated`, `shipping.ShipmentDelivered` | event | **publishes** them from their command's handler (keyed by `orderId`); **consumes** them in `default`. |
| `shipping.ShipmentDispatched` | event | **publishes** it from the shipment saga (keyed by `orderId`); **consumes** it in `default`. |
| `shipping.ShipmentCancelled` | event | **publishes** it from `shipping.CancelShipment` or from the shipment saga (keyed by `orderId`); **consumes** it in `default`; it ends a shipment saga still running. |
| `shipping.LabelReady` | event | **publishes** it from the poll handler (keyed by `shipmentId`; a notification on the webhook or the reply topic becomes it inside the service); **consumes** it in `default`; the shipment saga dispatches the shipment on it. |
| the fifteen story events of `example-a`, `example-b`, `example-c` and `example-e` | event | **consumes** them in `default`; `payments.PaymentCaptured` and `orders.OrderCancelled` set the shipment's flags `paid` and `orderCancelled`. |

- **Processors:** `default`: the six toy events, the nineteen story events, `shipping.LabelReady` and the library's
  `SagaCommandFailed` event. `audit`: `examples.AuditNote`.
- **Saga `shipping.Shipment`:** starts on every `shipping.ShipmentCreated`, associated by `shipmentId` (and by
  `orderId` from its start, for the invoice). It sends
  `shipping.RequestLabel`, then `shipping.PollCarrier` every 2 seconds for a `poll-` customer only, and gives the
  carrier 30 seconds. On `shipping.LabelReady` it stops polling, publishes `shipping.ShipmentDispatched` and then
  waits for the order's invoice: `billing.InvoiceIssued` (keyed `orderId`) schedules `shipping.MarkDelivered` 3
  seconds later, and no invoice within 15 seconds (`invoice-timeout`) cancels the shipment with the reason
  `NOT_INVOICED`. `shipping.ShipmentDelivered` ends it; the label deadline (no label in 30 s) publishes
  `shipping.ShipmentCancelled` with the reason `TIMEOUT`, and a command that failed for good with that failure's
  name, such as `UNKNOWN_OUTCOME`.
- **External source `partner`:** the reply topic `partner.example-d.events` and the webhook `POST /partner/webhook`,
  de-duplicated by `deliveryId`: a notification becomes `shipping.LabelReady`. So the shipment takes the carrier's
  answer by webhook, by reply topic and by polling.
- **Dead letters:** the Python library administers them in this instance (`app.dead_letters`), so the service's
  `/audit/dead-letters` endpoints need no hub or write token. A list larger than 100 is returned whole.

### example-e

The TypeScript service: a process on the npm package `snodra-messaging` 0.6.0, with the Kafka event store
(`snodra-messaging-kafka`), the SQL message store on MySQL (`snodra-messaging-sql`, `mysql2` its dependency), the
OpenTelemetry instrumentation (`snodra-messaging-observability`) and an HTTP API on `node:http`, no web framework,
on Node 24. Host port 8096 (`EXAMPLE_E_PORT`). Its neighbour is `example-a`, which closes the ring. Details:
[example-e/README.md](example-e/README.md).

| Type | Kind | What example-e does with it |
|---|---|---|
| `examples.CheckPalindrome` | command | **handles** it: replies `{word, palindrome}`, `palindrome` being `word` equal to its reverse in Unicode code points, counts one check for `word`, publishes `examples.PalindromeChecked`. **Sends** it to itself (`/toy/command`). `example-d` sends it through the ring. |
| `examples.CountPalindromes` | query | **handles** it: the count of checks for `word` on this instance. **Sends** it to itself (`/toy/query`). `example-d` sends it through the ring. |
| `examples.SendGreeting` | command | **sends** it to `example-a` (`/ring/command`). |
| `examples.CountGreetings` | query | **sends** it to `example-a` (`/ring/query`). |
| `examples.Inventory` | shared query | **handles** it (a count of 4); **sends** it to any instance and to every instance. |
| `examples.Rows` | shared streaming query | **handles** it; **sends** it to one instance of any service. |
| `examples.WatchCounter` | shared subscription query | **handles** it; **sends** it as a subscription. |
| `examples.OpenSubscriptions` | shared query | **handles** it; **sends** it to every instance. |
| `examples.PalindromeChecked` | event | **publishes** it (keyed by `word`); **consumes** it in `default`. |
| `examples.GreetingDelivered`, `examples.TextShouted`, `examples.TextReversed`, `examples.DiceRolled`, `examples.CoinFlipped` | event | **consumes** them in `default`. |
| `examples.AuditNote` | event | **publishes** it; **consumes** every service's notes in `audit`. |
| `billing.IssueInvoice` | command | **handles** it: resolves the invoice — an invoice already known replies its status and publishes nothing; otherwise it asks `orders.GetOrder` and `payments.GetPayment` first (a known order supplies the customer and SKU, a known payment the amount; missing fallbacks fail) — stores it `PENDING` and publishes `billing.InvoiceRequested` (nothing for a `noinvoice-` customer: the invoice stays `PENDING`). **Sends** it to itself (`POST /invoices`). |
| `billing.VoidInvoice` | command | **handles** it: a `PENDING` or `ISSUED` invoice becomes `VOIDED` and `billing.InvoiceVoided` is published. **Sends** it to itself (`POST /invoices/{invoiceId}/void`). |
| `billing.CreditInvoice` | command | **handles** it: an `ISSUED` invoice becomes `CREDITED` with credit note `cn-<orderId>` and `billing.CreditNoteIssued` is published. **Sends** it to itself (`POST /invoices/{invoiceId}/credit`). |
| `billing.GetInvoice`, `billing.ListInvoices`, `billing.WatchInvoice` | query, streaming query, subscription query | **handles** them; **sends** them to itself (`GET /invoices/{invoiceId}`, `GET /invoices`, `GET /invoices/{invoiceId}/watch`). |
| `billing.SubmitInvoice`, `billing.PollInvoice` | command | **handles** them with idempotent handlers: submit the invoice to `fake-partner` (`POST /jobs`, with this service's reply webhook and reply topic), and ask about a `poll-` job (`GET /jobs/{jobId}`), publishing `billing.InvoiceReady` when it is done. **Sends** them from the invoicing saga. |
| `examples.OrderFacts` | shared query | **handles** it: the status of the order's invoice and the billing events published for it; **sends** it to every instance (`/scatter/order-facts`). |
| `billing.InvoiceIssued`, `billing.InvoiceVoided`, `billing.CreditNoteIssued` | event | **publishes** them from the saga or the commands' handlers (keyed by `orderId`); **consumes** them in `default`. |
| `billing.InvoiceRequested`, `billing.InvoiceReady`, `billing.InvoiceFailed` | event | **publishes** them (private: declared by `example-e` only); **consumes** them in `default`. |
| the sixteen story events of `example-a`, `example-b`, `example-c` and `example-d` | event | **consumes** them in `default`; a captured payment issues the order's invoice, a cancelled order voids it, a refunded payment credits or voids it. |

- **Processors:** `default`: the six toy events, the nineteen story events, `billing.InvoiceRequested`,
  `billing.InvoiceReady`, `billing.InvoiceFailed` and the library's `SagaCommandFailed` event. `audit`:
  `examples.AuditNote`.
- **Saga `billing.Invoicing`:** starts on every `billing.InvoiceRequested`, associated by `invoiceId`. It sends
  `billing.SubmitInvoice`, then `billing.PollInvoice` every 2 seconds for a `poll-` customer only, and gives the
  invoicing authority 30 seconds. On `billing.InvoiceReady` it publishes `billing.InvoiceIssued` with the number
  `INV-<orderId>` and ends; a `noinvoice-` customer never starts it. At the deadline it publishes
  `billing.InvoiceFailed` with the reason `TIMEOUT`, and for a command that failed for good with that failure's
  name, such as `UNKNOWN_OUTCOME`; a voided invoice ends it so a late answer issues nothing.
- **External source `partner`:** the reply topic `partner.example-e.events` and the webhook `POST /partner/webhook`,
  de-duplicated by `deliveryId`: a notification becomes `billing.InvoiceReady`. So the invoice takes the authority's
  answer by webhook, by reply topic and by polling.
- **Dead letters:** the TypeScript library administers them in this instance (`app.deadLetters`), so the service's
  `/audit/dead-letters` endpoints need no hub or write token. A list larger than 100 is returned whole.

### fake-partner

The sandbox's external partner: a Spring Boot application in Kotlin with no Snodra library. It never talks to a hub.
One protocol, a job submitted and then answered, serves five roles, and "printed" reads "done" in all of them:

| Role | Customer | The job |
|---|---|---|
| printer | `example-a`'s postcard saga, `example-b`'s banner saga | a postcard (the greeting's name), a banner (the shouted text) |
| supplier | `example-b`'s restock saga | a restock of 100 units, named by the SKU |
| payment gateway | `example-c`'s payment saga | a payment, named by the customer |
| carrier | `example-d`'s shipment saga | a shipping label, named by the customer |
| invoicing/tax authority | `example-e`'s invoicing saga | an invoice, named by the customer |

Host port 8095 (`FAKE_PARTNER_PORT`); inside the sandbox it is `http://fake-partner:8080`. Its protocol is in
[contracts/partner.md](contracts/partner.md).

| Call | Who calls it | What the partner does |
|---|---|---|
| `POST /jobs` | the handlers of `examples.PrintPostcard`, `examples.PrintBanner`, `stock.OrderFromSupplier`, `payments.SubmitToGateway`, `shipping.RequestLabel` and `billing.SubmitInvoice` | Accepts a job (`jobId`, `name`, and the optional `replyWebhook` and `replyTopic`); the header `Idempotency-Key` is required, and a job is printed once per key. All five services send both reply targets with every job; the name's prefix decides which one the partner uses. |
| `GET /jobs/{jobId}` | the handlers of `examples.PollPrintJob`, `examples.PollBannerJob`, `stock.PollSupplier`, `payments.PollGateway`, `shipping.PollCarrier` and `billing.PollInvoice` | Answers the job's status: `PENDING`, then `DONE` once the job is printed, whatever reply target it named or none. |
| `POST <replyWebhook>` | the partner calls the customer's webhook: `/printer/webhook` on `example-a` and `example-b`, `/partner/webhook` on `example-c`, `example-d` and `example-e` | Sends the notification `{deliveryId, jobId, name}`, signed with `X-Snodra-Signature: sha256=<hex>` (HMAC-SHA256 of the raw body with the shared secret); retries every 2 seconds, at most 10 tries. |
| a record on `<replyTopic>` | the partner produces to the customer's topic, `partner.example-a.events` to `partner.example-e.events` | The same notification as the record's value, keyed by `jobId`. |

How it answers depends on the prefix of the job's `name`. A job with no reply target is notified to nobody; its
customer can only learn that it is done by polling. The sagas poll a `poll-` job and take every other answer on the
webhook or the reply topic:

| Prefix | What the partner does |
|---|---|
| `webhook-`, or none of these prefixes | accepts the job and, 1 second later, posts the notification to the webhook (to nobody when there is none); `GET /jobs/{jobId}` reads `DONE` from then on |
| `topic-` | accepts the job and, 1 second later, produces the notification to the reply topic (to nobody when there is none); `GET /jobs/{jobId}` reads `DONE` from then on |
| `poll-` | accepts the job and tells nobody; `GET /jobs/{jobId}` answers `DONE` 5 seconds after it was accepted (the slow partner) |
| `silent-` | accepts the job and never answers, and never reads `DONE` (the saga's timeout path) |
| `crash-` | stops its whole process before answering `POST /jobs` (the saga's unknown-outcome path); the sandbox restarts it |

## The infrastructure

Every container of the compose project `snodra-examples` (`infra/compose.yaml`):

| Container | Image | What it is for | Host port (variable) |
|---|---|---|---|
| `hub` | `snodra/snodra-server:0.11.1` | The first hub: routes the commands and queries, serves the dashboard. | 7001 HTTP and dashboard (`HUB_HTTP_PORT`), 7002 gRPC (`HUB_GRPC_PORT`) |
| `hub-2` | `snodra/snodra-server:0.11.1` | The second hub, independent of the first: stopping either leaves the calls running through the other. | 7011 HTTP and dashboard (`HUB2_HTTP_PORT`), 7012 gRPC (`HUB2_GRPC_PORT`) |
| `snodra-event-browser` | `snodra/snodra-event-browser:0.5.0` | Reads `snodra.events` and serves the dashboards' Events page, connected to both hubs. | none |
| `snodra-catalog` | built from `https://github.com/snodra/snodra-catalog.git#v0.2.0` | The schema catalogue add-on: records every contract version the hubs accept (database `catalog` on `postgres`), checks each new version under its type's compatibility policy (`BACKWARD` by default, enforcement `warn`), and keeps deprecation, retirement and an audit; connected to both hubs. Once the image is published, compose uses `image: snodra/snodra-catalog:0.2.0` instead of the build. | none |
| `catalog-db-init` | `postgres:18` | One-shot job: creates the database `catalog` of the add-on when it is missing. | none |
| `kafka` | `apache/kafka:4.4.0` | Kafka in KRaft mode, one node: the event store of every service and the partner's reply topics. | none |
| `kafka-init` | `apache/kafka:4.4.0` | One-shot job: creates `snodra.events` (6 partitions, 30 days retention). | none |
| `partner-topic-init` | `apache/kafka:4.4.0` | One-shot job: creates the partner's reply topics, `partner.example-a.events` to `partner.example-e.events` (1 partition, 1 day retention). | none |
| `mongodb` | `mongo:8.3.17` | A single-node replica set `rs0`: the message store of `example-a` and `example-d`. | none |
| `postgres` | `postgres:18` | The message store of `example-b` and `example-c` (databases `example_b` and `example_c`, created by `infra/postgres/init.sql`), and the catalogue add-on's database `catalog`. | none |
| `mysql` | `mysql:8.4` | The message store of `example-e` (database `example_e`, created by the image on its first start). | none |
| `otel-lgtm` | `grafana/otel-lgtm:0.38.1` | The OTLP receiver, Prometheus, Tempo, Loki and Grafana with the Snodra dashboards (from `infra/grafana/`). | 3000 (`GRAFANA_PORT`) |
| `fake-partner` | built from `fake-partner/Dockerfile` | The fake partner: printer, supplier, payment gateway, carrier and invoicing/tax authority. | 8095 (`FAKE_PARTNER_PORT`) |
| `example-a` | built from `example-a/Dockerfile` | The Kotlin example service. | 8091 (`EXAMPLE_A_PORT`) |
| `example-b` | built from `example-b/Dockerfile` | The Rust example service. | 8092 (`EXAMPLE_B_PORT`) |
| `example-c` | built from `example-c/Dockerfile` | The Go example service. | 8093 (`EXAMPLE_C_PORT`) |
| `example-d` | built from `example-d/Dockerfile` | The Python example service. | 8094 (`EXAMPLE_D_PORT`) |
| `example-e` | built from `example-e/Dockerfile` | The TypeScript example service. | 8096 (`EXAMPLE_E_PORT`) |

The hubs publish gRPC on 7002 and 7012 rather than 7000, because macOS's AirPlay receiver owns port 7000. Kafka
(`kafka:19092`), MongoDB (`mongodb:27017`), PostgreSQL (`postgres:5432`), MySQL (`mysql:3306`), the OTLP receiver
(`otel-lgtm:4317` gRPC, `otel-lgtm:4318` HTTP), the event browser and the catalogue add-on are deliberately not published on the host: they
are reached inside the compose network only. The PostgreSQL and MySQL credentials (`examples`/`examples`), the
partner's webhook secret (`dev-only-partner-webhook-secret`) and the hubs' write token are dev-only values for this
sandbox; never reuse them.

Two overlays change the sandbox: `infra/compose.quiet.yaml` (used by `make quiet`) sets `EXAMPLES_SCHEDULE: "off"` on
the five example services, and `infra/compose.scale.yaml` (used by `make scale`) replaces their fixed host ports with
ports Docker picks.

## The parameters

### The sandbox

The Makefile's variables. Set them on the command line, for example `make up HUB_HTTP_PORT=17001 GRAFANA_PORT=13000`;
make passes them on to compose.

| Variable | Default | What it does |
|---|---|---|
| `HUB_HTTP_PORT` | `7001` | host port of `hub`'s HTTP API and dashboard |
| `HUB_GRPC_PORT` | `7002` | host port of `hub`'s gRPC |
| `HUB2_HTTP_PORT` | `7011` | host port of `hub-2`'s HTTP API and dashboard |
| `HUB2_GRPC_PORT` | `7012` | host port of `hub-2`'s gRPC |
| `GRAFANA_PORT` | `3000` | host port of Grafana |
| `EXAMPLE_A_PORT` … `EXAMPLE_E_PORT` | `8091` … `8094`, `8096` | host ports of the example services |
| `FAKE_PARTNER_PORT` | `8095` | host port of `fake-partner` |
| `HUB_URL`, `HUB2_URL` | `http://localhost:$(HUB_HTTP_PORT)`, `http://localhost:$(HUB2_HTTP_PORT)` | the hubs, as the tests reach them |
| `GRAFANA_URL` | `http://localhost:$(GRAFANA_PORT)` | Grafana, as the tests reach it |
| `EXAMPLE_A_URL` … `EXAMPLE_E_URL` | `http://localhost:$(EXAMPLE_A_PORT)` … | the example services, as the tests reach them |
| `SERVICE`, `N` | none | the service and the number of instances of `make scale`; `SERVICE` also selects the logs of `make logs` |
| `EXAMPLES_SCHEDULE`, `EXAMPLES_SCHEDULE_MIN`, `EXAMPLES_SCHEDULE_MAX` | `on`, `30s`, `60s` | the built-in schedule of the five example services (compose passes them on) |
| `EXAMPLES_THROUGH_HUB` | `true` | `true` or `false`, nothing else: `on` and `off` are not accepted (on them `example-b` and `example-c` stop at startup). Whether the five example services send every command and query through a hub, those of their own types too (compose sets each library's setting from it, below); `false` brings back the libraries' default, where a command, or a point query not registered as shared, to a service's own type is answered in-process and the hubs do not count it. `make up` and `make quiet` use the value given to them, `true` when none is; `make scale`, `make test` and `make test-all` keep the value the running sandbox was started with (read from `example-a`'s container), unless one is given. `GET /info` of each service answers it as `throughHub` |

### The example services

What `infra/compose.yaml` gives each service, and the default the service uses when the variable is not set (when it
runs on the host, as each service's README explains). Every service also reads `HOSTNAME`, the `instance` it writes
(`local` when there is none).

| Variable | Service | In the sandbox | Default | What it does |
|---|---|---|---|---|
| `SNODRA_SERVICE_NAME` | b, c, d, e | `example-b`, `example-c`, `example-d`, `example-e` | b: required; c: `example-c`; d: `example-d`; e: `example-e` | the service's name (example-a's is in its `application.yaml`) |
| `SERVER_PORT` | all five | `8080` | a: `8091`; b: `8092`; c: `8093`; d: `8094`; e: `8096` | the HTTP port |
| `SNODRA_SERVER_ADDRESS` | all five | `static://hub:7000,hub-2:7000` | a: `static://localhost:7002,static://localhost:7012`; b, c, d, e: `static://snodra-server:7000` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP_SERVERS` | all five | `kafka:19092` | a: `localhost:9092`; b, c, d, e: `kafka:19092` | Kafka, the event store |
| `SNODRA_STORE_MONGO_URI` | a | `mongodb://mongodb:27017/example-a?replicaSet=rs0` | `mongodb://localhost:27017/example-a?replicaSet=rs0&directConnection=true` | MongoDB, the message store |
| `DATABASE_URL` | b | `postgres://examples:examples@postgres:5432/example_b` | `postgres://examples:examples@localhost:5432/example_b` | PostgreSQL, the message store |
| `SNODRA_STORE_SQL_URL` | c | `postgres://examples:examples@postgres:5432/example_c` | `postgres://examples:examples@localhost:5432/example_c` | PostgreSQL, the message store |
| `SNODRA_STORE_MONGO_URI` | d | `mongodb://mongodb:27017/?replicaSet=rs0` | `mongodb://localhost:27017/?replicaSet=rs0` | MongoDB, the message store |
| `SNODRA_STORE_MONGO_DATABASE` | d | `example-d` | `example-d` | the service's database |
| `SNODRA_STORE_SQL_URL`, `SNODRA_STORE_SQL_DIALECT` | e | `mysql://examples:examples@mysql:3306/example_e?allowPublicKeyRetrieval=true`, `mysql` | `mysql://examples:examples@localhost:3306/example_e`, `mysql` | MySQL, the message store |
| `SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB` | all five | `true` (`EXAMPLES_THROUGH_HUB`) | `false` | the library's shared setting: every command and query through a hub, its own types' too |
| `EXAMPLES_NEIGHBOUR` | all five | a: `example-b`; b: `example-c`; c: `example-d`; d: `example-e`; e: `example-a` | the same | the next service in the ring |
| `EXAMPLES_SCHEDULE` | all five | `on` (`off` under `make quiet`) | `on` | the built-in schedule, `on` or `off` |
| `EXAMPLES_SCHEDULE_MIN` | all five | `30s` | `30s` | the shortest wait before a round |
| `EXAMPLES_SCHEDULE_MAX` | all five | `60s` | `60s` | the longest wait before a round |
| `PARTNER_URL` | all five | `http://fake-partner:8080` | `http://localhost:8095` | where `fake-partner` is |
| `PARTNER_WEBHOOK_SECRET` | all five | `dev-only-partner-webhook-secret` | the same | the webhook secret shared with `fake-partner` (a dev-only value) |
| `PARTNER_REPLY_WEBHOOK` | all five | `/printer/webhook` on a and b, `/partner/webhook` on c, d and e, as `http://example-<x>:8080/...` | `http://localhost:<the HTTP port>/printer/webhook` on a and b, `/partner/webhook` on c, d and e | the service's webhook as the partner reaches it, sent with every job |
| `PARTNER_TOPIC` | all five | `partner.example-a.events` to `partner.example-e.events` | the same | the service's reply topic, sent with every job and consumed by the service |
| `SNODRA_OTLP_METRICS_ENABLED` | a | `true` | `false` | metrics over OTLP/HTTP on or off |
| `SNODRA_OTLP_METRICS_ENDPOINT` | a | `http://otel-lgtm:4318/v1/metrics` | `http://localhost:4318/v1/metrics` | where the metrics go |
| `SNODRA_OTLP_METRICS_STEP` | a | `5s` | `60s` | how often the metrics are exported |
| `SNODRA_OTLP_ENDPOINT` | b, c, d, e | `http://otel-lgtm:4317` | unset: no metrics | the OTLP/gRPC endpoint of the metrics |
| `OTEL_METRIC_EXPORT_INTERVAL` | b, c, d, e | `5000` | `60000` | how often the metrics are exported, in milliseconds |

### fake-partner

From `infra/compose.yaml` and `fake-partner/src/main/resources/application.yaml`:

| Variable | In the sandbox | Default | What it does |
|---|---|---|---|
| `SERVER_PORT` | `8080` | `8095` | the HTTP port |
| `PARTNER_REPLY_HOSTS` | `example-a,example-b,example-c,example-d,example-e` | `localhost` | the hosts a job's `replyWebhook` may name (comma-separated); any other is refused with 400 |
| `PARTNER_WEBHOOK_SECRET` | `dev-only-partner-webhook-secret` | the same | the secret the notifications are signed with |
| `KAFKA_BOOTSTRAP` | `kafka:19092` | `localhost:9092` | Kafka, for the reply topics |
| `PARTNER_PRINT_DELAY` | not set | `1s` | how long printing takes: after it a `webhook-`, `topic-` or unprefixed job is notified (to the reply target it named, if any) and reads `DONE` |
| `PARTNER_POLL_DELAY` | not set | `5s` | how long a `poll-` job stays `PENDING` (it is never notified) |

### The hubs and the add-ons

From `infra/compose.yaml`; both hubs get the same settings.

| Variable | Container | In the sandbox | What it does |
|---|---|---|---|
| `SNODRA_SERVER_LISTEN` | hubs | `0.0.0.0:7000` | the gRPC listener |
| `SNODRA_SERVER_HTTP_LISTEN` | hubs | `0.0.0.0:7001` | the HTTP API and dashboard listener |
| `SNODRA_SERVER_LOG` | hubs | `info` | the log level |
| `SNODRA_SERVER_OTLP_ENDPOINT` | hubs | `http://otel-lgtm:4317` | where the hubs' metrics go |
| `OTEL_METRIC_EXPORT_INTERVAL` | hubs | `5000` | how often the metrics are exported, in milliseconds |
| `SNODRA_SERVER_GRAFANA_URL` | hubs | `http://localhost:${GRAFANA_PORT:-3000}` | the dashboard's link to Grafana |
| `SNODRA_SERVER_PEERS` | hubs | `http://localhost:${HUB_HTTP_PORT:-7001},http://localhost:${HUB2_HTTP_PORT:-7011}` | both dashboards as the browser reaches them |
| `SNODRA_SERVER_DASHBOARD_WRITE_TOKEN_FILE` | hubs | `/etc/snodra-server/control/dashboard-write.token` | the write token of the processor controls; set by `infra/.secrets/hub-control.env`, which `make up` generates |
| `SNODRA_SERVER_ADDRESS` | event browser | `static://hub:7000,hub-2:7000` | the hubs |
| `SNODRA_KAFKA_BOOTSTRAP_SERVERS` | event browser | `kafka:19092` | Kafka |
| `SNODRA_EVENT_BROWSER_SOURCES` | event browser | `snodra.events` | the topics it reads |
| `SNODRA_OTLP_ENDPOINT` | event browser | `http://otel-lgtm:4317` | where its metrics go |
| `SNODRA_SERVER_ADDRESS` | catalogue add-on | `static://hub:7000,hub-2:7000` | the hubs |
| `SNODRA_CATALOG_DATABASE_URL` | catalogue add-on | `postgres://examples:examples@postgres:5432/catalog` | its PostgreSQL database |
| `SNODRA_OTLP_ENDPOINT` | catalogue add-on | `http://otel-lgtm:4317` | where its metrics go |

## The tests

The suite in [tests/](tests/) is written in Python with pytest. It checks the sandbox over HTTP (and over the first hub's
gRPC port, with the Python library, for the catalogue probe): the example services'
API, the hubs' JSON API and Prometheus through Grafana; the disruptive tests also run make and Docker Compose. It runs
with uv, which installs its dependencies on the first run.

```sh
make test       # everything except the disruptive tests
make test-all   # the disruptive tests too: they scale and recreate containers
make test-clean # checks that make down leaves nothing behind; brings the sandbox down
```

`make test` and `make test-all` first run `make quiet`, because the tests need a sandbox that sends nothing on its own,
and run `make up` afterwards when the schedule was on. Their exit status is pytest's. The tests cover the contracts,
the behaviour every service has in common (parity), the ring, the topology and the schema catalogue as the hubs see
them (with the catalogue add-on: a probe registers a breaking version of a type of its own, which the hubs accept with
an `incompatible` last check and an `INCOMPATIBLE` notice, `tests/test_catalogue_addon.py`), the partner sagas (the postcards, the banners and the story's restock, payment, shipment and invoicing sagas,
each with every way the partner answers), the order story, the schedule, `make scale`, and the metrics in Grafana. They
take several minutes: on one machine, about 15 minutes for `make test` and about 17 for `make test-all`, which adds
the disruptive cases (the `crash-` partner of every partner saga, a stopped `example-c` holding an order, `make
scale`, recreated containers).

The tests carry markers: `parity`, `platform`, `ring`, `sagas`, `story`, `schedule`, `disruptive` and `clean`
(`tests/conftest.py` describes each). `story` marks the order story: each domain's commands, queries, lists and
watches on its owner (`tests/story/test_domain.py`) and whole orders across the five services: one for each outcome of
[contracts/messages.md, Outcomes by prefix](contracts/messages.md#outcomes-by-prefix) but `crash-` (completed, out of
stock, declined, the three ways the partners answer, the payment deadline of a `silent-` customer, the invoice wait
of a `noinvoice-` customer, a refunded payment's credit note, the compensation of
a `nocapture-` customer's late refusal), a cancellation on request and an order held while `example-c` is stopped
(`tests/story/test_orders.py`). The `crash-` path is tested saga by saga. The story's partner
sagas are under `sagas` (`tests/sagas/test_story_sagas.py`). To run only the story, against a quiet sandbox:

```sh
make quiet
cd tests && uv run pytest -m "story and not disruptive"
```

The suite runs in either through-hub mode. `make test` and `make test-all` keep the mode the sandbox runs in, and a
direct pytest run reads it from the services' `GET /info` (`throughHub`) unless `EXAMPLES_THROUGH_HUB` is set; with
`false`, the assertions that need every request through a hub are relaxed (`test_the_story_is_on_the_hubs` checks
`example-a` as a sender of the fulfilment saga's four commands to the other services only) or skipped
(`test_schedule_own_types_cross_the_hub`).

With other host ports than the defaults, export the URLs the suite reads (`EXAMPLE_A_URL` … `EXAMPLE_E_URL`,
`HUB_URL`, `HUB2_URL`, `GRAFANA_URL`) before you run pytest yourself; `make test` passes them on.

For an isolated run, give the Makefile the project and every port on its command line, then give pytest the same
project through `COMPOSE_PROJECT_NAME` and the same `*_PORT`/URL values (the schedule tests run `make` themselves and
must recreate that project, not the default one):

```sh
make PROJECT=snodra-examples-t29-full HUB_HTTP_PORT=17021 HUB_GRPC_PORT=17022 \
  HUB2_HTTP_PORT=17031 HUB2_GRPC_PORT=17032 GRAFANA_PORT=13100 \
  EXAMPLE_A_PORT=18191 EXAMPLE_B_PORT=18192 EXAMPLE_C_PORT=18193 EXAMPLE_D_PORT=18194 \
  EXAMPLE_E_PORT=18196 FAKE_PARTNER_PORT=18195 quiet
cd tests && COMPOSE_PROJECT_NAME=snodra-examples-t29-full EXAMPLES_THROUGH_HUB=true \
  HUB_HTTP_PORT=17021 HUB_GRPC_PORT=17022 HUB2_HTTP_PORT=17031 HUB2_GRPC_PORT=17032 \
  GRAFANA_PORT=13100 EXAMPLE_A_PORT=18191 EXAMPLE_B_PORT=18192 EXAMPLE_C_PORT=18193 \
  EXAMPLE_D_PORT=18194 EXAMPLE_E_PORT=18196 FAKE_PARTNER_PORT=18195 \
  HUB_URL=http://localhost:17021 HUB2_URL=http://localhost:17031 GRAFANA_URL=http://localhost:13100 \
  uv run pytest -q -m "not disruptive and not clean"
make PROJECT=snodra-examples-t29-full down
```

`COMPOSE_PROJECT_NAME` defaults to `snodra-examples`; `tests/sandbox.py`, `test_clean.py` and the schedule tests use
it for every `make` and `docker compose` call.

`make test-all` ends with every test passed: every service's instrumentation records the event- and saga-processing
metrics the metric tests look for.

Each service also has unit tests that need no Docker; its README says how to run them.

## The contracts

[contracts/](contracts/) is the reference that every service implements and the tests check:

| File | What it fixes |
|---|---|
| [contracts/messages.md](contracts/messages.md) | Every message type: wire name, kind, owner, who declares it, JSON fields, replies and examples; the order story's values, outcomes by prefix, sagas and event handlers. |
| [contracts/http.md](contracts/http.md) | The HTTP API every example service serves (the order story's endpoints included), its errors, and the built-in schedule. |
| [contracts/partner.md](contracts/partner.md) | The protocol of `fake-partner` in its five roles, the settings of its customers and the sagas' side. |
| [contracts/schemas/](contracts/schemas/) | The JSON Schemas of the types that more than one service declares; every service uses these bytes as they are. |

## Repository layout

| Path | What it holds |
|---|---|
| `example-a/` … `example-e/` | The five example services, each with its own README, Dockerfile and unit tests. |
| `fake-partner/` | The fake partner. |
| `contracts/` | The message, HTTP and partner contracts and the shared schemas. |
| `infra/` | `compose.yaml` and its two overlays, the Grafana dashboards, the PostgreSQL init script and `scripts/dev-hub-pki.sh`, which generates the dev-only secrets. |
| `tests/` | The end-to-end test suite. |
| `Makefile` | The commands above. |

## Licence

Apache License 2.0, see [LICENSE](LICENSE).
