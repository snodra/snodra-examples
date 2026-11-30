# Message contracts

<!--
  tests/test_contracts.py parses this file. Keep, exactly:
  - the table under "## Types": its header row, one row per type, the columns in that order;
  - one heading per type, titled with the type name, which the row's Example link points to;
  - under that heading, the JSON blocks tagged after the language: `json payload` (every type), `json reply`
    (a command or a point query), `json item` (a streaming query), `json initial` and `json update` (a subscription
    query). A type with schema files has its blocks validated against them.
-->

The message types of the four example services (`example-a`, `example-b`, `example-c`, `example-d`): their wire
names, kinds, owners, JSON fields and replies. Every service implements exactly these. The HTTP side of the services is
in [http.md](http.md).

## Conventions

- **Field names** are the JSON names on the wire, as written here, in every language.
- **Versions.** Every type is version 1. The reply, item, initial and update types have **no message-type name** (they
  are plain structures; their names in this page are documentation only), so the response document of a request type
  is titled `<request type>.Response`, version 1.
- **Values.** `at` is an RFC 3339 timestamp in UTC with a trailing `Z` (fractional seconds allowed, any number of
  digits): `"2026-11-30T12:00:00.123Z"`. Counts, values and row numbers are integers. Every other field is a string.
- **A sender writes every field**, optional ones included: `Rows.failAt` is `0` when no row should fail,
  `OpenSubscriptions.scope` is `"all"`.
- **`service`** in a reply is the answering service's name (`example-a` … `example-d`); **`instance`** is the answering
  instance's host name (the container's `HOSTNAME`, `local` when there is none).
- **Text rules.** Upper case changes the ASCII letters `a`-`z` to `A`-`Z` and leaves every other character as it is
  (`"straße-é"` → `"STRAßE-é"`); reversing reverses the Unicode code points; `len(x)` counts Unicode code points. The
  tests use ASCII values only.
- **Counts are per instance and in memory**: lost on restart, and with several instances of one service a count
  query answers for the instance it reaches.
- **Events** go to the event store's default source, except the two `…Printed` events, see their sections. Each
  service consumes the five toy events in its `default` processor and `examples.AuditNote` in its `audit` processor.
  The key of each event is given with the type.

## Which types have schema files

A hub with its schema catalogue on refuses a service whose contract for a type is live with another schema, and two
libraries never generate the same document. So services in different languages that **declare** one type must declare
the same checked-in schema for it (the library-author page *Message contracts*, "Services in different languages").
A service declares a contract for every command and query type it **handles**, and an event contract for every event
type it **consumes**; a sender and a publisher declare nothing.

**The rule applied here: a type has schema files when more than one service declares it.** That is:

- the four shared queries, which all four services serve: `<type>.json` (the payload) and `<type>.response.json`
  (the response: the reply, the stream item, or the subscription's initial and update together under `$defs`);
- the five toy events and `examples.AuditNote`, which all four services consume: `<type>.json`.

The toy commands and queries are handled by their owner only (the neighbour sends them by wire name and declares
nothing), and the partner sagas' types are handled and consumed only by the saga's own service, so they have none; each
library generates their documents.

The files are in [schemas/](schemas/), and **the checked-in bytes are canonical**: every service declares each file as
its override for the type exactly as it is here, byte for byte (a copy in its build, checked by its tests against this
directory), never reformatted or regenerated. Through its library:

| Library | Payload or event document | Response document |
|---|---|---|
| Kotlin | the classpath resource `snodra/schemas/<type>.v1.schema.json` | `snodra/schemas/<type>.Response.v1.schema.json` |
| Rust | `schema = include_str!(..)` in `message_type!` | `response_schema = include_str!(..)` |
| Go | `JSONSchema() []byte` on the type | `ResponseJSONSchema() []byte` on the request type |
| Python | `message_type(..., schema=...)` | `message_type(..., response_schema=...)` |

## Types

Owner: the service that handles a command or query (`all four` for a shared one), or the service that publishes an
event. Declared by: the services that declare it to the hub (handle it, or consume the event). Shared schema: `yes`
when more than one service declares it.

| Type | Kind | Owner | Declared by | Shared schema | Schema files | Example |
|---|---|---|---|---|---|---|
| `examples.SendGreeting` | command | example-a | example-a | no | – | [example](#examplessendgreeting) |
| `examples.CountGreetings` | query | example-a | example-a | no | – | [example](#examplescountgreetings) |
| `examples.GreetingDelivered` | event | example-a | all four | yes | `examples.GreetingDelivered.json` | [example](#examplesgreetingdelivered) |
| `examples.Shout` | command | example-b | example-b | no | – | [example](#examplesshout) |
| `examples.Reverse` | query | example-b | example-b | no | – | [example](#examplesreverse) |
| `examples.TextShouted` | event | example-b | all four | yes | `examples.TextShouted.json` | [example](#examplestextshouted) |
| `examples.TextReversed` | event | example-b | all four | yes | `examples.TextReversed.json` | [example](#examplestextreversed) |
| `examples.RollDice` | command | example-c | example-c | no | – | [example](#examplesrolldice) |
| `examples.CountRolls` | query | example-c | example-c | no | – | [example](#examplescountrolls) |
| `examples.DiceRolled` | event | example-c | all four | yes | `examples.DiceRolled.json` | [example](#examplesdicerolled) |
| `examples.FlipCoin` | command | example-d | example-d | no | – | [example](#examplesflipcoin) |
| `examples.CountFlips` | query | example-d | example-d | no | – | [example](#examplescountflips) |
| `examples.CoinFlipped` | event | example-d | all four | yes | `examples.CoinFlipped.json` | [example](#examplescoinflipped) |
| `examples.Inventory` | shared query | all four | all four | yes | `examples.Inventory.json`, `examples.Inventory.response.json` | [example](#examplesinventory) |
| `examples.Rows` | shared streaming query | all four | all four | yes | `examples.Rows.json`, `examples.Rows.response.json` | [example](#examplesrows) |
| `examples.WatchCounter` | shared subscription query | all four | all four | yes | `examples.WatchCounter.json`, `examples.WatchCounter.response.json` | [example](#exampleswatchcounter) |
| `examples.OpenSubscriptions` | shared query | all four | all four | yes | `examples.OpenSubscriptions.json`, `examples.OpenSubscriptions.response.json` | [example](#examplesopensubscriptions) |
| `examples.AuditNote` | event | all four | all four | yes | `examples.AuditNote.json` | [example](#examplesauditnote) |
| `examples.PrintPostcard` | command | example-a | example-a | no | – | [example](#examplesprintpostcard) |
| `examples.PollPrintJob` | command | example-a | example-a | no | – | [example](#examplespollprintjob) |
| `examples.PostcardPrinted` | event | example-a | example-a | no | – | [example](#examplespostcardprinted) |
| `examples.PostcardFailed` | event | example-a | example-a | no | – | [example](#examplespostcardfailed) |
| `examples.PrintBanner` | command | example-b | example-b | no | – | [example](#examplesprintbanner) |
| `examples.PollBannerJob` | command | example-b | example-b | no | – | [example](#examplespollbannerjob) |
| `examples.BannerPrinted` | event | example-b | example-b | no | – | [example](#examplesbannerprinted) |
| `examples.BannerFailed` | event | example-b | example-b | no | – | [example](#examplesbannerfailed) |

No message increments a counter: a command has one owner and the counter is served by all four, so each service
increments its own counter over HTTP (`POST /counters/{name}/increment`).

## The toys

Each service owns one toy: a command that publishes an event and a query. Its neighbour sends both by wire name
(`example-a` → `example-b` → `example-c` → `example-d` → `example-a`); its value field is what `POST /ring/command`
and `POST /toy/command` take as `value`. A blank value is refused before anything is sent.

| Owner | Command, reply | Query, reply | Event | Value field |
|---|---|---|---|---|
| example-a | `SendGreeting` → `GreetingAccepted` | `CountGreetings` → `GreetingCount` | `GreetingDelivered` | `name` |
| example-b | `Shout` → `Shouted` | `Reverse` → `Reversed` | `TextShouted`, `TextReversed` | `text` |
| example-c | `RollDice` → `Roll` | `CountRolls` → `RollCount` | `DiceRolled` | `player` |
| example-d | `FlipCoin` → `Flip` | `CountFlips` → `FlipCount` | `CoinFlipped` | `caller` |

### examples.SendGreeting

Command owned by `example-a`. The handler makes a new `id` (a random UUID), counts one greeting for `name`, publishes
`examples.GreetingDelivered` keyed by `name`, and replies `GreetingAccepted{id, name}`. Every delivered greeting also
starts the postcard saga (below).

```json payload
{"name": "Ada"}
```

```json reply
{"id": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "name": "Ada"}
```

### examples.CountGreetings

Query owned by `example-a`: how many `SendGreeting` for `name` this instance handled (0 for a name it never saw).
Reply `GreetingCount{name, count}`.

```json payload
{"name": "Ada"}
```

```json reply
{"name": "Ada", "count": 3}
```

### examples.GreetingDelivered

Event published by `example-a` while handling `SendGreeting`, keyed by `name`; `id` is the `GreetingAccepted.id`.

```json payload
{"id": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "name": "Ada", "at": "2026-11-30T12:00:00.123Z"}
```

### examples.Shout

Command owned by `example-b`: replies `Shouted{text}` with `text` in upper case (ASCII letters only, see
[Conventions](#conventions)) and publishes
`examples.TextShouted` with the upper-case text, keyed by the original `text`. Every shout also starts the banner saga
(below).

```json payload
{"text": "Ada"}
```

```json reply
{"text": "ADA"}
```

### examples.Reverse

Query owned by `example-b`: replies `Reversed{text}` with `text` reversed and publishes `examples.TextReversed` with
the reversed text, keyed by the original `text`.

```json payload
{"text": "Ada"}
```

```json reply
{"text": "adA"}
```

### examples.TextShouted

Event published by `example-b` while handling `Shout`: `text` is the shouted (upper-case) text.

```json payload
{"text": "ADA", "at": "2026-11-30T12:00:00.123Z"}
```

### examples.TextReversed

Event published by `example-b` while handling `Reverse`: `text` is the reversed text.

```json payload
{"text": "adA", "at": "2026-11-30T12:00:00.123Z"}
```

### examples.RollDice

Command owned by `example-c`: replies `Roll{player, value}` with `value = len(player) % 6 + 1`, counts one roll for
`player`, and publishes `examples.DiceRolled` keyed by `player`.

```json payload
{"player": "Ada"}
```

```json reply
{"player": "Ada", "value": 4}
```

### examples.CountRolls

Query owned by `example-c`: how many `RollDice` for `player` this instance handled. Reply `RollCount{player, count}`.

```json payload
{"player": "Ada"}
```

```json reply
{"player": "Ada", "count": 2}
```

### examples.DiceRolled

Event published by `example-c` while handling `RollDice`, keyed by `player`; `value` is the rolled value.

```json payload
{"player": "Ada", "value": 4, "at": "2026-11-30T12:00:00.123Z"}
```

### examples.FlipCoin

Command owned by `example-d`: replies `Flip{caller, side}` with `side` `"heads"` when `len(caller)` is even, else
`"tails"`, counts one flip for `caller`, and publishes `examples.CoinFlipped` keyed by `caller`.

```json payload
{"caller": "Ada"}
```

```json reply
{"caller": "Ada", "side": "tails"}
```

### examples.CountFlips

Query owned by `example-d`: how many `FlipCoin` for `caller` this instance handled. Reply `FlipCount{caller, count}`.

```json payload
{"caller": "Ada"}
```

```json reply
{"caller": "Ada", "count": 1}
```

### examples.CoinFlipped

Event published by `example-d` while handling `FlipCoin`, keyed by `caller`; `side` is `"heads"` or `"tails"`.

```json payload
{"caller": "Ada", "side": "tails", "at": "2026-11-30T12:00:00.123Z"}
```

## Shared queries

All four services serve these four types (registered as shared), so a point query reaches one instance of any of them
and a scatter-gather asks every instance of all of them.

### examples.Inventory

Shared query: how many of `item` the answering instance holds. Reply `InventoryLevel{service, instance, item, count,
answered}`: `count` is fixed per service (`example-a` 7, `example-b` 3, `example-c` 5, `example-d` 9) and `answered`
is how many `examples.Inventory` queries this instance has answered, this one included.

```json payload
{"item": "widget"}
```

```json reply
{"service": "example-b", "instance": "3f2a9c1d0b7e", "item": "widget", "count": 3, "answered": 12}
```

### examples.Rows

Shared streaming query: the answering instance streams `count` items `Row{service, instance, n}`, `n` from 1 to
`count`, in order, paced by the collector's credits. With `failAt > 0` the handler fails on reaching row `failAt`
(rows `1 … failAt - 1` were streamed), so the collector gets `HANDLER_ERROR`. `failAt` is optional (0).

```json payload
{"count": 10, "failAt": 0}
```

```json item
{"service": "example-c", "instance": "9d8e7f6a5b4c", "n": 1}
```

### examples.WatchCounter

Shared subscription query on an in-memory counter per `name`, kept by each instance (each instance has its own
counters; nothing is shared between instances or services).

How the hub runs it: at the open, **every live instance of every service** that serves the type becomes a target of
the subscription, and **one** of them, chosen as for a point query, also answers the initial result. So:

- **the initial result** is `Counter{service, instance, name, value}`: the current value of that one instance's
  counter `name` (0 for a name nobody incremented on that instance);
- **the updates** are `CounterChanged{service, instance, name, value}` (the same fields): every target emits one
  each time its own counter `name` is incremented (`POST /counters/{name}/increment` on that instance), with that
  instance's new value. The increments of one instance's counter are emitted in the order of their values. An
  instance that starts after the open is not a target, and the hub never resubscribes one that leaves.
- What a test may rely on: an increment made on the service the subscription request went to (one instance of it,
  running when the subscription opened) always produces an update for that subscriber, with `service` that service;
  for a name nobody incremented before, the initial value is 0 whoever answers it, and that service's updates are 1,
  2, …

The initial result and an update may come from different services, as in the examples below.

```json payload
{"name": "visits"}
```

```json initial
{"service": "example-a", "instance": "1a2b3c4d5e6f", "name": "visits", "value": 0}
```

```json update
{"service": "example-d", "instance": "7c6b5a4d3e2f", "name": "visits", "value": 1}
```

### examples.OpenSubscriptions

Shared query: how many subscriptions (of any type) the answering instance serves as a handler at the moment it
answers. `scope` is reserved and always `"all"` (optional). Reply `SubscriptionCount{service, instance, open}`.
Closing is asynchronous: after a subscriber cancels, `open` drops once the cancel has reached the instance, so a test
polls until it sees the value it expects.

```json payload
{"scope": "all"}
```

```json reply
{"service": "example-c", "instance": "9d8e7f6a5b4c", "open": 1}
```

## The audit note

### examples.AuditNote

Event published by any service from `POST /audit/notes`, keyed by `key` (the notes of one key are handled in order).
Every service consumes every service's notes in its `audit` processor, so a note published by one service is handled
by all running services. The handler fails, and the record becomes a dead letter, when `text` starts with `fail-`
(always), or starts with `poison` while the service's failure switch is on (`POST /audit/failing?on=true`).

```json payload
{"key": "k1", "text": "hello", "at": "2026-11-30T12:00:00.123Z"}
```

## Partner sagas

Two services each run a saga that gets something printed by `fake-partner` (a fake printer), whatever way the partner
answers: on the service's webhook, on the service's partner topic, or when polled. How the partner answers depends on
a lower-case prefix of the job's name: `webhook-`, `topic-`, `poll-`, `silent-` (never answers), `crash-` (dies
during the call). The saga gives the partner 30 seconds; a `poll-` job is polled every 2 seconds. It ends with the
`…Printed` event, or publishes the `…Failed` event with `reason` `TIMEOUT` or the name of the failure of a command it
sent (for example `UNKNOWN_OUTCOME`). These types are private to the saga's service. The partner's protocol, the
settings and the timings are in [partner.md](partner.md).

### examples.PrintPostcard

Command owned by `example-a` (sent by its postcard saga, which starts on every `examples.GreetingDelivered`; `jobId`
is the greeting's `id`): submit the postcard of `name` to the partner, with an idempotency key. No reply content.

```json payload
{"jobId": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "name": "webhook-ada"}
```

```json reply
{}
```

### examples.PollPrintJob

Command owned by `example-a`: ask the partner about job `jobId`, poll number `attempt` (from 1); the handler publishes
`examples.PostcardPrinted` when the job is done. No reply content.

```json payload
{"jobId": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "attempt": 1}
```

```json reply
{}
```

### examples.PostcardPrinted

Event of `example-a`: the partner printed the postcard of `jobId` (reported by webhook, by the partner topic, or found
by polling). It is published to the event store only when the poll handler finds the job done. A notification on the
webhook or on the reply topic becomes this event inside the service (the library hands it to the service's own handlers
and saga) and is not published.

```json payload
{"jobId": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "name": "webhook-ada"}
```

### examples.PostcardFailed

Event of `example-a`, published by the saga keyed by `name`: the postcard of `jobId` was not printed.

```json payload
{"jobId": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "name": "silent-ada", "reason": "TIMEOUT"}
```

### examples.PrintBanner

Command owned by `example-b` (sent by its banner saga, which starts on every `examples.TextShouted`; `jobId` is
`banner-` followed by the shouted text in lower case, ASCII letters `A`-`Z` to `a`-`z` only, and `text` is that
lower-case text, so the partner reads its prefix): print `text` as a banner. One banner per job id: a text shouted
again while its banner is in flight starts nothing new; a text shouted again after its banner ended is printed again.
No reply content.

```json payload
{"jobId": "banner-webhook-ada", "text": "webhook-ada"}
```

```json reply
{}
```

### examples.PollBannerJob

Command owned by `example-b`: ask the partner about banner job `jobId`, poll number `attempt` (from 1); the handler
publishes `examples.BannerPrinted` when the job is done. No reply content.

```json payload
{"jobId": "banner-poll-ada", "attempt": 1}
```

```json reply
{}
```

### examples.BannerPrinted

Event of `example-b`: the partner printed the banner of `jobId` (reported by webhook, by the partner topic, or found by
polling). It is published to the event store only when the poll handler finds the job done. A notification on the
webhook or on the reply topic becomes this event inside the service (the library hands it to the service's own handlers
and saga) and is not published.

```json payload
{"jobId": "banner-webhook-ada", "text": "webhook-ada"}
```

### examples.BannerFailed

Event of `example-b`: the banner of `jobId` was not printed.

```json payload
{"jobId": "banner-silent-ada", "text": "silent-ada", "reason": "TIMEOUT"}
```
