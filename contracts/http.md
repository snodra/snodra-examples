# HTTP contract

The HTTP API that every example service serves, the same in every language: `example-a`, `example-b`, `example-c`,
`example-d` and `example-e`, on the host ports 8091, 8092, 8093, 8094 and 8096 by default (`EXAMPLE_A_PORT` …
`EXAMPLE_E_PORT`; 8095 is `fake-partner`'s). The
message types it sends and answers are in [messages.md](messages.md), the protocol of `fake-partner` in
[partner.md](partner.md). The tests in `tests/` speak only this API.

Bodies are JSON (`content-type: application/json`) in both directions. A query parameter not given takes the value
shown in the path as its default, except `value` (`/ring/query`, `/toy/query`) and `name` (`/subscribe/counter`),
which are required, and the filters marked optional. A JSON example is given for every request body and every answer;
the values in them are examples.

A body field has the JSON type its endpoint names. A string field given as a number, boolean, object, array or `null` is
a 400 `BAD_REQUEST`. A number field follows its schema type, as JSON Schema does: a field of type **integer** (every
number field of these bodies, `quantity` and `amount`) accepts any JSON number with an integral value, `3`, `3.0` and
`3e0` alike, and refuses a number with a fractional part (`3.5`), a string, a boolean and `null` with a 400
`BAD_REQUEST`; a field of type **number** would accept any JSON number (no endpoint has one). The range checks stand: an
integer below its endpoint's minimum, or beyond a 32-bit signed integer (above 2147483647, the one bound of every
integer body field), is a 400. No service converts one JSON type into another. The query-string parameters are not JSON
and keep their own rules.

Each service has a **neighbour**, the next one in the ring: `example-a` → `example-b` → `example-c` → `example-d` →
`example-e` → `example-a`.

**`instance`**, wherever a service writes it (`/info`, the replies of the shared queries, counters, rows), is the
instance's host name: the container's `HOSTNAME`, or `local` when there is none.

**Texts are not normative.** Every `message` of an error body, the `error` text of a dead letter, a retry's `detail` and
a reset's `target` text are for people; their wording may differ between services. Tests match codes, statuses,
fields and values, never these texts.

## Errors

Every error answer has this body, except `POST /printer/webhook` and `POST /partner/webhook` (their answers have no body):

```json
{"error": "NO_HANDLER", "message": "no handler registered for type examples.Shout"}
```

`error` is one of these codes, with this status:

| Status | `error` | When |
|---|---|---|
| 400 | `BAD_REQUEST` | a parameter or a body the service refuses: missing, blank, negative or not a number where a number is wanted, a body that is not JSON, or a body field of another JSON type than its endpoint names (`value` not a string, `key` given as a number, an integer given as a string, a boolean, `null` or a number with a fractional part) |
| 404 | `NOT_FOUND` | no such resource (an unknown path, a dead letter, a postcard or banner outcome, an order, payment, shipment or invoice the instance does not know) |

and, when a request through the hub fails, the name of the hub's error code (`ErrorCode` of the hub protocol), or
`UNAVAILABLE` when the service has no connection to any hub:

| Hub error code | Status | Meaning |
|---|---|---|
| `NO_HANDLER` | 503 | no live instance serves the type (or the requested versions) |
| `TIMEOUT` | 504 | no answer within the timeout |
| `HANDLER_DISCONNECTED` | 503 | the instance the request went to closed its stream before replying |
| `HANDLER_ERROR` | 502 | the handler failed |
| `UNAUTHENTICATED` | 502 | the handling service wanted an authenticated caller and got none |
| `INVALID_REQUEST` | 502 | the payload could not be read, or the request does not fit the type |
| `PERMISSION_DENIED` | 403 | access control refused the request |
| `RESOURCE_EXHAUSTED` | 503 | the target's queue at the hub, or its session buffer, is full |
| `CANCELLED` | 502 | the hub ended the stream or the subscription (its maximum duration) |
| `ERROR_CODE_UNSPECIFIED` | 502 | an error without a code |
| `UNAVAILABLE` (the service's own) | 503 | the service has no connection to a hub |

`message` is the message of the hub or of the handler; it is not normative.

## GET /info

What the service is and how it stands with the hub.

```json
{"service": "example-a", "language": "kotlin", "library": "com.damoreira.snodra:snodra-messaging",
 "libraryVersion": "0.10.1", "instance": "1a2b3c4d5e6f", "neighbour": "example-b", "rejection": null,
 "throughHub": true}
```

| Field | Value |
|---|---|
| `service` | the service's name, `example-a` … `example-e` |
| `language` | `kotlin`, `rust`, `go`, `python` or `typescript` (table below) |
| `library` | the published name of the Snodra library the service is built on (table below) |
| `libraryVersion` | that library's version as the build resolved it, `MAJOR.MINOR.PATCH` with no leading `v` (Go's `v0.22.0` is written `0.22.0`) |
| `instance` | this instance's host name (`HOSTNAME`, `local` when there is none) |
| `neighbour` | the next service in the ring |
| `rejection` | the message of the hub's last refusal of this service's `Register` since it started, or `null` |
| `throughHub` | whether the service's library sends every command and query through a hub, those of its own types too (its setting as the library read it: `true` in the sandbox, from `EXAMPLES_THROUGH_HUB`), or answers a command, or a point query not registered as shared, of its own type in-process (`false`, the library's default) |

| Service | `language` | `library` |
|---|---|---|
| example-a | `kotlin` | `com.damoreira.snodra:snodra-messaging` (Maven group and artifact) |
| example-b | `rust` | `snodra-messaging` (the crate) |
| example-c | `go` | `github.com/snodra/snodra-messaging-go` (the module path) |
| example-d | `python` | `snodra-messaging` (the PyPI distribution) |
| example-e | `typescript` | `snodra-messaging` (the npm package) |

## The ring and the toy

The toys are in [messages.md, The toys](messages.md#the-toys). Each service sends its neighbour's toy and its own:

| Service | `/ring/*` sends (to the neighbour) | `/toy/*` sends (to itself) |
|---|---|---|
| example-a | `examples.Shout`, `examples.Reverse` (`text`) | `examples.SendGreeting`, `examples.CountGreetings` (`name`) |
| example-b | `examples.RollDice`, `examples.CountRolls` (`player`) | `examples.Shout`, `examples.Reverse` (`text`) |
| example-c | `examples.FlipCoin`, `examples.CountFlips` (`caller`) | `examples.RollDice`, `examples.CountRolls` (`player`) |
| example-d | `examples.CheckPalindrome`, `examples.CountPalindromes` (`word`) | `examples.FlipCoin`, `examples.CountFlips` (`caller`) |
| example-e | `examples.SendGreeting`, `examples.CountGreetings` (`name`) | `examples.CheckPalindrome`, `examples.CountPalindromes` (`word`) |

The `value` becomes the one field of the message. A missing or blank `value`, or a `value` that is not a JSON string,
is a 400 `BAD_REQUEST`; a failed request answers as in [Errors](#errors).

The answer of these four endpoints is `{"target", "type", "reply"}`: `target` is the service that owns the type (the
neighbour for `/ring/*`, the service itself for `/toy/*`), `type` the wire name sent, and `reply` the reply exactly as
received.

What a toy query answers, by owner (for `/toy/query` on that service, and `/ring/query` on its predecessor):

| Owner | Toy query | `reply` |
|---|---|---|
| example-a | `examples.CountGreetings` | `{"name", "count"}`: how many greetings for `name` this instance handled |
| example-b | `examples.Reverse` | `{"text"}`: the value reversed. **No count**: a test of example-b checks the reversed text |
| example-c | `examples.CountRolls` | `{"player", "count"}`: how many rolls for `player` this instance handled |
| example-d | `examples.CountFlips` | `{"caller", "count"}`: how many flips for `caller` this instance handled |
| example-e | `examples.CountPalindromes` | `{"word", "count"}`: how many palindrome checks for `word` this instance handled |

### POST /ring/command

Sends the neighbour's toy command through the hub. Request:

```json
{"value": "Ada"}
```

Answer of `example-a` (its neighbour is `example-b`):

```json
{"target": "example-b", "type": "examples.Shout", "reply": {"text": "ADA"}}
```

### GET /ring/query?value=Ada

Sends the neighbour's toy query through the hub. Answer of `example-a`:

```json
{"target": "example-b", "type": "examples.Reverse", "reply": {"text": "adA"}}
```

### POST /toy/command

Sends the service's own toy command to itself. **In the sandbox it goes through a hub** like every command and query
(`infra/compose.yaml` turns on each library's setting to send everything through a hub, `EXAMPLES_THROUGH_HUB`), so the
hubs count it. With the library's default it is answered **in-process**: the library hands it to the instance's own
handler without a hub. The handler publishes the toy's event either way. Request:

```json
{"value": "Ada"}
```

Answer of `example-c`:

```json
{"target": "example-c", "type": "examples.RollDice", "reply": {"player": "Ada", "value": 4}}
```

### GET /toy/query?value=Ada

Sends the service's own toy query to itself, like the command: through a hub in the sandbox, in-process with the
library's default (a point query not registered as shared; a shared, streaming or subscription query goes through a hub
even to its own service). With one instance the count is that instance's; with several (`make scale`) the hub sends the
query to any instance, which answers its own count, as it does for `/ring/query`. Answer of `example-c`:

```json
{"target": "example-c", "type": "examples.CountRolls", "reply": {"player": "Ada", "count": 1}}
```

## GET /events/seen?type=&contains=

The toy events (`examples.GreetingDelivered`, `examples.TextShouted`, `examples.TextReversed`, `examples.DiceRolled`,
`examples.CoinFlipped`, `examples.PalindromeChecked`) and the nineteen story events ([messages.md, Plain event handlers](messages.md#plain-event-handlers))
that this instance's `default` processor handled, newest last. The instance keeps the last 200 in memory; the filters
apply to those.

- `type` (optional): only events of exactly this type.
- `contains` (optional): only events with **any** string value in their payload (any field: `name`, `text`, `id`,
  `at`, …) that contains this text, **case-sensitive**. Tests use unique ASCII values, so a match is theirs.

Each `payload` is the event's JSON as received. Answer of `GET /events/seen?contains=Ada`:

```json
[
  {"type": "examples.GreetingDelivered",
   "payload": {"id": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "name": "Ada", "at": "2026-11-30T12:00:00.123Z"}},
  {"type": "examples.DiceRolled", "payload": {"player": "Ada", "value": 4, "at": "2026-11-30T12:00:01.456Z"}}
]
```

## Shared queries

### GET /inventory?item=widget

`examples.Inventory` as a point query: one instance of any service answers. A blank `item` is a 400. Answer, the
`InventoryLevel` as the handler wrote it:

```json
{"service": "example-b", "instance": "3f2a9c1d0b7e", "item": "widget", "count": 3, "answered": 12}
```

### GET /scatter/inventory?item=widget&maxResults=0

`examples.Inventory` as a scatter-gather to every live instance of every service that serves it, with a deadline of
3 seconds for the whole gather. A blank `item` or a negative `maxResults` is a 400.

- `maxResults` 0: the gather ends when every target answered, or at the deadline.
- `maxResults` above 0: the gather ends as soon as that many **successful** parts arrived. The answer holds the parts
  that arrived until then (those successes, and any failed part that came before them); the answers after the end are
  dropped and the targets that had not answered are cancelled, **not** counted in `timedOut`.

The answer lists the parts in the order they arrived. In a part, `service` and `instance` are what the hub says about
the target (its service name and the instance id it registered with the hub, which the library chooses and which is
generally **not** the host name), while `result` is the `InventoryLevel` exactly as the handler wrote it (its
`instance` is the host name). A part has either a `result` or an `error` (`code`, the hub error code name, and
`message`), the other one `null`. `failed` counts the parts with an error; `timedOut` counts the targets that had not
answered when the deadline ended the gather (they have no part), and is 0 when the gather ended otherwise. A gather
with failed or missing parts is still a 200; a gather with no target at all is a 503 `NO_HANDLER`.

```json
{
  "parts": [
    {"service": "example-a", "instance": "0c2f6e1a-8d4b-4b7e-9a3c-5f1d2e3a4b5c",
     "result": {"service": "example-a", "instance": "1a2b3c4d5e6f", "item": "widget", "count": 7, "answered": 4},
     "error": null},
    {"service": "example-c", "instance": "example-c-7f3d", "result": null,
     "error": {"code": "HANDLER_DISCONNECTED", "message": "the instance closed its stream before replying"}}
  ],
  "failed": 1,
  "timedOut": 0
}
```

### GET /stream/rows?count=10&credit=64&maxResults=0&take=0&failAt=0

Streams `examples.Rows` `{count, failAt}` from one instance of any service and collects the stream, then answers.

| Parameter | Meaning | Refused (400) |
|---|---|---|
| `count` | rows asked for | below 0 |
| `credit` | the credit window: how many rows may be in flight before the collector grants more | below 1 |
| `maxResults` | above 0, the hub ends the stream after that many rows and cancels the handler | below 0 |
| `take` | above 0, the collector stops after that many rows and cancels the stream itself (a `Cancel` to the hub, which cancels the handler) | below 0 |
| `failAt` | above 0, the handler fails on that row | below 0 |

The stream's idle timeout is 5 seconds: the hub ends it with `TIMEOUT` when no row arrives within it. The answer is
**200** with the rows in the order they arrived, their number, and the service that streamed them (the `service` of
the first row, `null` when there are none). A stream ended by `maxResults` or stopped by `take` is a normal end: 200
with `min(count, maxResults)` or `min(count, take)` rows. Answer of `count=3`:

```json
{
  "rows": [
    {"service": "example-c", "instance": "9d8e7f6a5b4c", "n": 1},
    {"service": "example-c", "instance": "9d8e7f6a5b4c", "n": 2},
    {"service": "example-c", "instance": "9d8e7f6a5b4c", "n": 3}
  ],
  "count": 3,
  "service": "example-c"
}
```

A stream that ends with an error (`failAt`, the idle timeout, the handler gone) answers with that error's status and
body; the rows received before are not returned. `failAt=3`:

```json
{"error": "HANDLER_ERROR", "message": "Rows failed at row 3"}
```

### GET /subscribe/counter?name=visits&updates=1&timeoutMs=10000

Subscribes to `examples.WatchCounter` `{name}`, collects the initial result and then up to `updates` updates, and
cancels the subscription, in every case (also on an error). `timeoutMs` is the subscription's timeout for the initial
result and, separately, bounds the wait for the updates. A blank `name`, a negative `updates` or a `timeoutMs` below
1 is a 400.

Who answers what is in [messages.md, examples.WatchCounter](messages.md#exampleswatchcounter): the initial result
comes from one instance of any service; an update comes from every instance whose own counter `name` is incremented
(`POST /counters/{name}/increment`). An increment on the service this request went to always produces an update for
this subscriber.

The answer:

- **200**, `complete` `true`: the initial result and all the `updates` asked for arrived (also when 0 were asked for);
- **200**, `complete` `false`: the wait for the updates ran out, or the subscription ended cleanly before enough
  updates came; `updates` holds the ones that arrived;
- **an error** (status and body as in [Errors](#errors)): no initial result in time (504 `TIMEOUT`), or the
  subscription ended with an error before or after the initial result (for example 503 `HANDLER_DISCONNECTED` when
  the last target went away, 502 `CANCELLED`); the initial result and the updates received are then not returned.

```json
{
  "initial": {"service": "example-c", "instance": "9d8e7f6a5b4c", "name": "visits", "value": 0},
  "updates": [
    {"service": "example-a", "instance": "1a2b3c4d5e6f", "name": "visits", "value": 1}
  ],
  "complete": true
}
```

### POST /counters/{name}/increment

Adds one to this instance's own counter `name` and emits the change (`CounterChanged`, the new value) to every
subscription of that name this instance serves. No request body. A blank `name` is a 400. Answer, the `Counter` with
the new value:

```json
{"service": "example-a", "instance": "1a2b3c4d5e6f", "name": "visits", "value": 1}
```

### GET /subscribe/open

`examples.OpenSubscriptions` `{"scope": "all"}` as a scatter-gather to every instance that serves it, with a deadline
of 3 seconds. The answer is the list of `SubscriptionCount`, one per instance that answered, in the order they arrived;
the instances that failed or did not answer in time are left out.

`open` is the number of subscriptions the answering instance serves at the moment it answers. Every instance of every
service is a target of each `examples.WatchCounter` subscription, so one open subscription shows as 1 on every
instance. Opening and closing are asynchronous: a cancel reaches the targets a moment later, so a test polls until it
sees the value it expects rather than expecting it at once. While one subscription is open:

```json
[
  {"service": "example-a", "instance": "1a2b3c4d5e6f", "open": 1},
  {"service": "example-b", "instance": "3f2a9c1d0b7e", "open": 1},
  {"service": "example-c", "instance": "9d8e7f6a5b4c", "open": 1},
  {"service": "example-d", "instance": "7c6b5a4d3e2f", "open": 1},
  {"service": "example-e", "instance": "5e4d3c2b1a0f", "open": 1}
]
```

## Audit

The service's `audit` processor and the administration of its dead letters. Every service's processor consumes every
service's `examples.AuditNote` ([messages.md](messages.md#examplesauditnote)), so a note published on one service is
handled, or parked as a dead letter, by every running service.

The handler fails on a note whose `text` starts with `fail-`, always, and on one whose `text` starts with `poison` while
the failure switch is on. A failed note becomes a dead letter; the later notes of its key are parked behind it
(`SEQUENCED`) while other keys flow. Tests use a unique key per note.

The processor has a second handler, registered so that a replay does not run it, as a side effect that must happen
once (it would notify someone): `/audit/notified` lists what it handled.

The sandbox is closed; a real service puts its own authorization in front of such endpoints.

### POST /audit/notes

Publishes an `examples.AuditNote` with `at` now, keyed by `key`. A blank `key` is a 400; `text` may be empty. Request:

```json
{"key": "k1", "text": "hello"}
```

Answer, **202**, the published note:

```json
{"key": "k1", "text": "hello", "at": "2026-11-30T12:00:00.123Z"}
```

### POST /audit/failing?on=true

Turns the failure switch on or off. `on` is `true` or `false`; a missing `on`, or any other value, is a 400
`BAD_REQUEST` and leaves the switch as it was. The switch starts off. Answer:

```json
{"failing": true}
```

### GET /audit/handled

The notes the processor's handler handled, in order, in memory (lost on restart; a reset replays them, so they are
listed again):

```json
[{"key": "k1", "text": "hello", "at": "2026-11-30T12:00:00.123Z"}]
```

### GET /audit/notified

The notes the second handler handled, each once (a replay adds nothing):

```json
[{"key": "k1", "text": "hello", "at": "2026-11-30T12:00:00.123Z"}]
```

### GET /audit/resets

The resets of this service's `audit` processor, in order, in memory. An entry is recorded when a reset of the `audit`
processor is driven from the hub (its dashboard or its API, for this service) and the library runs the processor's
reset handler, before the replay starts; the handler records the reset. Every service records them. A reset that
replays nothing (an empty range) is not recorded.

| Field | Value |
|---|---|
| `operationId` | the hub's id of the reset operation |
| `target` | where the processor was moved: `earliest`, `latest`, `timestamp <epoch milliseconds>` or `offsets {<partition>=<offset>, …}` (text, not normative) |
| `ranges` | what this instance replays, one entry per partition: offsets `from <= offset < until` of `partition` |

```json
[{"operationId": "op-1", "target": "earliest", "ranges": [{"partition": 0, "from": 0, "until": 9}]}]
```

### GET /audit/dead-letters?processor=&limit=100

The dead letters of `processor` (optional: of every processor of the service), at most `limit` (at least 1). An
unknown processor, or a `limit` below 1 or not a number, is a 400. The whole list is returned however large: no
service cuts it at 100.

```json
[
  {"id": "audit:snodra.events:0:42", "processor": "audit", "key": "k2", "eventType": "examples.AuditNote",
   "reason": "HANDLER_FAILED", "attempts": 3, "error": "IllegalStateException: the note fail-1 fails on purpose",
   "blockedBy": null},
  {"id": "audit:snodra.events:0:43", "processor": "audit", "key": "k2", "eventType": "examples.AuditNote",
   "reason": "SEQUENCED", "attempts": 0, "error": "Sequenced: an earlier letter for this key is parked: audit:snodra.events:0:42",
   "blockedBy": "audit:snodra.events:0:42"}
]
```

| Field | Value |
|---|---|
| `id` | the letter's id, opaque: use it as given in the paths below |
| `processor` | the processor that parked it |
| `key`, `eventType` | the record's key and `type` header, `null` when it had none |
| `reason` | `HANDLER_FAILED`, `SEQUENCED` (waits behind an earlier letter of its key) or `INVALID` (cannot be handled: discard only) |
| `attempts` | handler attempts so far (0 for `SEQUENCED` and `INVALID`) |
| `error` | `<error type>: <message>` (text, not normative) |
| `blockedBy` | for `SEQUENCED`, the letter it waits behind, else `null` |

### GET /audit/dead-letters/count?processor=

How many dead letters `processor` has (optional: every processor of the service). An unknown processor is a 400.

```json
{"count": 2}
```

### POST /audit/dead-letters/{id}/retry

Retries one letter once. The answer is **always 200**, whatever the retry did, with the result in the body; an
unknown letter is a 200 with `NotFound`, not a 404.

```json
{"result": "Failed", "detail": "IllegalStateException: the note fail-1 fails on purpose"}
```

| `result` | Meaning | `detail` |
|---|---|---|
| `Retried` | the handler ran and the letter is deleted | `null` |
| `Duplicate` | the handler had already run; the letter is deleted | `null` |
| `Failed` | the handler failed again; the letter stays, with one more attempt | the failure (text) |
| `Blocked` | an earlier letter of its key is still parked: retry that one first; nothing ran | the id of that letter |
| `Skipped` | the letter is of another version of its type than the processor consumes; it is deleted | text, such as `letter is version 2, the processor consumes version 1` |
| `NotRetriable` | an `INVALID` letter: discard it | `null` |
| `NotFound` | no such letter | `null` |

### POST /audit/dead-letters/retry-all?processor=audit

Retries every letter of `processor`, key by key in order. An unknown processor is a 400. Answer, the letters retried
(or found duplicate), failed again, still blocked behind a failure, and skipped (`INVALID`, gone, or of another
version):

```json
{"retried": 0, "failed": 1, "blocked": 1, "skipped": 0}
```

### DELETE /audit/dead-letters/{id}

Discards one letter: 200 with no body; 404 `NOT_FOUND` when there is no such letter.

## Partner sagas (all five)

Every service takes the partner's answer by webhook, by topic or by poll. `example-a` (the postcard saga) and
`example-b` (the banner saga) serve `POST /printer/webhook`; `example-c` (the payment saga), `example-d` (the shipment
saga) and `example-e` (the invoicing saga) serve `POST /partner/webhook`. The sagas and their message types are in [messages.md, Partner
sagas](messages.md#partner-sagas) and [messages.md, The story's sagas](messages.md#the-storys-sagas), the partner's
side, the settings and the timings in [partner.md](partner.md): a greeting sent to `example-a` gets a postcard, a shout
sent to `example-b` gets a banner, a payment sent to `example-c` is authorized or declined, a shipment sent to
`example-d` is dispatched, an invoice sent to `example-e` is issued, and the prefix of the name (`webhook-`, `topic-`, `poll-`, `silent-`, `crash-`) decides how
`fake-partner` answers.

### POST /printer/webhook (example-a, example-b)

`fake-partner` tells the service a job is printed. Request:

```json
{"deliveryId": "printed-banner-webhook-ada-0d5f9b8e-3c1a-4f2b-9e6d-7a8b9c0d1e2f:1", "jobId": "banner-webhook-ada",
 "name": "webhook-ada"}
```

The request is verified against the shared secret (`PARTNER_WEBHOOK_SECRET`) on its **raw body**, before the body is
read, as [partner.md, The webhook](partner.md#the-webhook) says. `deliveryId` is the partner's id of the delivery, one
per print ([partner.md, The notification](partner.md#the-notification)): the service applies a delivery once, however
often it is sent and whichever way (webhook or topic) it comes. `example-a`
turns it into `examples.PostcardPrinted{jobId, name}`, `example-b` into `examples.BannerPrinted{jobId, text}` (`text`
is `name`), or, for a restock job (`jobId` starting with `restock-`), into `stock.SupplierDelivered{jobId, sku}`
(`sku` is `name`) for its restock saga ([messages.md, The story's sagas](messages.md#the-storys-sagas)).

The answers have no body: **200** for a new and for a repeated delivery, **401** for a missing or wrong secret or
signature, **400** for a body that is no notification, **500** for any other failure (the partner retries).

### POST /partner/webhook (example-c, example-d, example-e)

`fake-partner` tells the service the gateway answered a payment, the carrier made a shipment's label or the invoicing
authority accepted an invoice. The request is the same notification as `/printer/webhook`'s, verified the same way on
the **raw body** before it is read ([partner.md, The webhook](partner.md#the-webhook)): `example-c` turns it into
`payments.GatewayAnswered{paymentId: jobId, customer: name}`, `example-d` into
`shipping.LabelReady{shipmentId: jobId, customer: name}`, `example-e` into
`billing.InvoiceReady{invoiceId: jobId, customer: name}`. `deliveryId` is the partner's id of the delivery: the service
applies a delivery once, however often it is sent and whichever way (webhook or topic) it comes.

The answers have no body: **200** for a new and for a repeated delivery, **401** for a missing or wrong secret or
signature, **400** for a body that is no notification, **413** for a body over the 1 MiB limit (refused before the
signature is checked), **500** for any other failure (the partner retries).

### GET /postcards/{jobId} (example-a)

How the postcard of `jobId` (the greeting's `id`) ended: `status` `PRINTED` (`reason` `null`), or `FAILED` with its
`reason` (`TIMEOUT`, or the failure of a command the saga sent, such as `UNKNOWN_OUTCOME`). 404 `NOT_FOUND` while the
postcard is in flight or for an unknown job.

```json
{"jobId": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "status": "PRINTED", "reason": null}
```

```json
{"jobId": "0b9a8c7d-6e5f-4a3b-2c1d-0e9f8a7b6c5d", "status": "FAILED", "reason": "TIMEOUT"}
```

### GET /banners/{jobId} (example-b)

How the banner of `jobId` (`banner-` followed by the shouted text in ASCII lower case) ended: `status` `PRINTED`, with
no `reason` field, or `FAILED` with its `reason`. 404 `NOT_FOUND` while the banner is in flight or for an unknown job.

```json
{"jobId": "banner-webhook-ada", "status": "PRINTED"}
```

```json
{"jobId": "banner-silent-ada", "status": "FAILED", "reason": "TIMEOUT"}
```

For `GET /postcards/{jobId}` and `GET /banners/{jobId}` alike, the outcome is kept in memory by the instance that
handled the event; with several instances, ask each.

## The story

The order story of [messages.md, The story](messages.md#the-story): `example-a` serves the orders, `example-b` the
stock, `example-c` the payments, `example-d` the shipments, `example-e` the invoices, and all five serve
`GET /scatter/order-facts`. What the
prefixes of `sku` and `customer` decide is in [messages.md, Outcomes by prefix](messages.md#outcomes-by-prefix), the
values (stock, price, deadlines) in [messages.md, The story: values](messages.md#the-story-values).

- **The story's state is per instance and in memory**: lost on restart; with several instances of a service, an order's
  state may sit on another instance than the one an endpoint reaches. In the sandbox every command and query goes
  through a hub, the service's own included: a command carries a routing key (below), so the commands of one key reach
  the same instance through either hub, while a point query is sent to any instance (the hub ignores a query's key), so
  with several instances `GET` of a record, and the `payments.GetPayment` of `…/capture` and `…/refund`, may answer 404
  (or, for an SKU, the initial level) from an instance that does not hold it. No test runs the story on more than one
  instance of a service.
- **`example-c`: the partner answers by webhook, by topic or by poll.** A `poll-` customer's job is polled; a
  `webhook-`, `topic-` or unprefixed one's `payments.GatewayAnswered` arrives on `POST /partner/webhook` or on
  `partner.example-c.events`.
- **`example-d`: the partner answers by webhook, by topic or by poll.** A `poll-` customer's job is polled; a
  `webhook-`, `topic-` or unprefixed one's `shipping.LabelReady` arrives on `POST /partner/webhook` or on
  `partner.example-d.events`. A dispatched shipment is delivered once its order is invoiced (`billing.InvoiceIssued`),
  and cancelled `NOT_INVOICED` when no invoice is issued within `INVOICE_DEADLINE`.
- **`example-e`: the partner answers by webhook, by topic or by poll.** A `poll-` customer's job is polled; a
  `webhook-`, `topic-` or unprefixed one's `billing.InvoiceReady` arrives on `POST /partner/webhook` or on
  `partner.example-e.events`. A `noinvoice-` customer's invoice is never submitted: it stays `PENDING` until it is voided.
- **Refused, 400 `BAD_REQUEST`:** a missing or blank string of a body, a blank id in the path, a missing `quantity` or
  `amount` or one below 1, a negative `take`, a `credit` below 1, a negative `updates`, a `timeoutMs` below 1. An
  optional id of a body (`orderId` of `POST /orders`, `paymentId`, `shipmentId`, `invoiceId`) may be left out; given,
  it is a string that is not blank.
- **Commands answer the handler's reply**, as received. A command the handler refuses (out of stock, a refused
  capture) is a 502 `HANDLER_ERROR`, and so is a command whose event cannot be published (its change taken back,
  [messages.md, A failed publish](messages.md#the-story-values)): sent again, it publishes then. The one exception is a
  reservation whose `stock.StockLow` alone cannot be published: it answers its reply, without the restock order (same
  section). Any other failed
  request answers as in [Errors](#errors).
- **Routing keys.** An endpoint sends its command with the order's `orderId` as routing key when the request names it
  or the endpoint learned it (`…/capture` and `…/refund` ask `payments.GetPayment` first); otherwise with the id it has
  (`sku` for a restock, `shipmentId` for a shipment's cancel or delivery, `invoiceId` for an invoice's void or credit).

### POST /orders (example-a)

Sends `orders.PlaceOrder`; `orderId` is made as `ord-<uuid>` (a random UUID) when the request has none. Request:

```json
{"customer": "webhook-ada", "sku": "mug-blue", "quantity": 2, "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

Answer, **202**, the reply (`PLACED`, or the current status of an order already known):

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "PLACED"}
```

### POST /orders/{orderId}/cancel (example-a)

Sends `orders.CancelOrder{orderId, reason: "REQUESTED", detail: ""}`. No request body. Answer, 200, the reply; 404
`NOT_FOUND` when its status is `UNKNOWN`:

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CANCELLED"}
```

### GET /orders/{orderId} (example-a)

Sends `orders.GetOrder`, then `billing.GetInvoice{invoiceId: inv-<orderId>}` (to `example-e`): when the invoice's status
is not `UNKNOWN`, its `status`, `number` and `creditNoteId` fill `invoiceStatus`, `invoiceNumber` and `creditNoteId`;
when that query fails, the order keeps the values `example-a` recorded. Answer, 200, the `Order`; 404 `NOT_FOUND` when
its status is `UNKNOWN`:

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2,
 "amount": 20, "status": "COMPLETED", "reason": "", "detail": "", "dispatched": true, "refunded": false,
 "stockReleased": false, "shipmentCancelled": false,
 "invoiced": true, "invoiceStatus": "ISSUED", "invoiceNumber": "INV-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "creditNoteId": ""}
```

### POST /stock/{sku}/reserve (example-b)

Sends `stock.ReserveStock{orderId, sku, quantity}`, `sku` from the path. Request:

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "quantity": 2}
```

Answer, 200, the reply; out of stock, 502 `HANDLER_ERROR`:

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "sku": "mug-blue", "quantity": 2, "level": 98}
```

### POST /stock/{sku}/release (example-b)

Sends `stock.ReleaseStock{orderId}`; the reservation is found by `orderId`, whatever its SKU (the path's `sku` is not
sent). Request:

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

Answer, 200, the reply (`released` `false` when there was nothing to release):

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "released": true}
```

### POST /stock/{sku}/restock (example-b)

Sends `stock.Restock{sku, quantity}`, `sku` from the path. Request:

```json
{"quantity": 100}
```

Answer, 200, the `StockLevel` after it:

```json
{"sku": "mug-blue", "level": 198, "reserved": 2, "restockStatus": "NONE", "restockReason": ""}
```

### GET /stock/{sku} (example-b)

Sends `stock.GetStockLevel`. Answer, 200, the `StockLevel`, never 404 (an SKU never touched answers its initial level):

```json
{"sku": "mug-blue", "level": 98, "reserved": 2, "restockStatus": "NONE", "restockReason": ""}
```

### POST /payments (example-c)

Sends `payments.AuthorizePayment`; `paymentId` is `pay-<orderId>` when the request has none. Request:

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "amount": 20,
 "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

Answer, **202**, the reply (`PENDING`, or the current status of a payment already known):

```json
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "PENDING"}
```

### POST /payments/{paymentId}/capture (example-c)

Asks `payments.GetPayment` first: an unknown payment is a 404 `NOT_FOUND` and nothing is sent. Then sends
`payments.CapturePayment{paymentId}`. No request body. Answer, 200, the reply; a refused capture, 502
`HANDLER_ERROR`:

```json
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CAPTURED"}
```

### POST /payments/{paymentId}/refund (example-c)

Asks `payments.GetPayment` first: an unknown payment is a 404 `NOT_FOUND` and nothing is sent. Then sends
`payments.RefundPayment{paymentId}`. No request body. Answer, 200, the reply:

```json
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "REFUNDED"}
```

### GET /payments/{paymentId} (example-c)

Sends `payments.GetPayment`. Answer, 200, the `Payment`; 404 `NOT_FOUND` when its status is `UNKNOWN`:

```json
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "amount": 20, "status": "CAPTURED", "reason": "", "orderCancelled": false,
 "settled": false}
```

### POST /shipments (example-d)

Sends `shipping.CreateShipment`; `shipmentId` is `ship-<orderId>` when the request has none. Request:

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2,
 "shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

Answer, **202**, the reply (`CREATED`, or the current status of a shipment already known):

```json
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CREATED"}
```

### POST /shipments/{shipmentId}/cancel (example-d)

Sends `shipping.CancelShipment{shipmentId}`. No request body. Answer, 200, the reply; 404 `NOT_FOUND` when its status
is `UNKNOWN`:

```json
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CANCELLED"}
```

### POST /shipments/{shipmentId}/delivered (example-d)

Sends `shipping.MarkDelivered{shipmentId}`. No request body. Answer, 200, the reply (unchanged unless the shipment was
`DISPATCHED`); 404 `NOT_FOUND` when its status is `UNKNOWN`:

```json
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "DELIVERED"}
```

### GET /shipments/{shipmentId} (example-d)

Sends `shipping.GetShipment`. Answer, 200, the `Shipment`; 404 `NOT_FOUND` when its status is `UNKNOWN`:

```json
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2, "status": "DELIVERED", "reason": "", "paid": true,
 "orderCancelled": false}
```

### POST /invoices (example-e)

Sends `billing.IssueInvoice`; `invoiceId` is `inv-<orderId>` and `paymentId` `pay-<orderId>` when the request has none.
`orderId`, `customer` and `sku` are required and not blank, `amount` an integer of at least 1. The handler asks
`orders.GetOrder` and `payments.GetPayment` first ([messages.md, billing.IssueInvoice](messages.md#billingissueinvoice)),
so a known order or payment supplies its own values. Request:

```json
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue", "amount": 20,
 "invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

Answer, **202**, the reply (`PENDING`, or the current status of an invoice already known):

```json
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "PENDING"}
```

### POST /invoices/{invoiceId}/void (example-e)

Sends `billing.VoidInvoice{invoiceId, reason: "REQUESTED"}`. No request body. Answer, 200, the reply; 404 `NOT_FOUND`
when its status is `UNKNOWN`:

```json
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "VOIDED"}
```

### POST /invoices/{invoiceId}/credit (example-e)

Sends `billing.CreditInvoice{invoiceId, reason: "REQUESTED"}`. No request body. Answer, 200, the reply (unchanged
unless the invoice was `ISSUED`); 404 `NOT_FOUND` when its status is `UNKNOWN`:

```json
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CREDITED"}
```

### GET /invoices/{invoiceId} (example-e)

Sends `billing.GetInvoice`. Answer, 200, the `Invoice`; 404 `NOT_FOUND` when its status is `UNKNOWN`:

```json
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
 "amount": 20, "status": "ISSUED", "number": "INV-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "reason": "",
 "creditNoteId": "", "at": "2026-11-30T12:00:04.345Z"}
```

### Lists: GET R?prefix=&take=0&credit=64

Each service serves one on its resource `R`: `/orders` (`orders.ListOrders`), `/stock` (`stock.ListStock`),
`/payments` (`payments.ListPayments`), `/shipments` (`shipping.ListShipments`), `/invoices` (`billing.ListInvoices`).
It streams the type with `{prefix}`
(`prefix` optional, `""`: all) and collects the stream, then answers **200** `{"items": […], "count": n}`, the items in
the order they arrived. `credit` is the credit window, as in `/stream/rows`; `take` above 0 stops the collector after
that many items and cancels the stream (a normal end: 200 with at most `take` items). The stream's idle timeout is
5 seconds; a stream that ends with an error answers with that error's status and body, as `/stream/rows`.

### GET /orders?prefix=ord-&take=0&credit=64 (example-a)

```json
{"items": [{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
            "quantity": 2, "amount": 20, "status": "PLACED", "reason": "", "detail": "", "dispatched": false,
            "refunded": false, "stockReleased": false, "shipmentCancelled": false,
            "invoiced": false, "invoiceStatus": "", "invoiceNumber": "", "creditNoteId": ""}],
 "count": 1}
```

### GET /stock?prefix=mug-&take=0&credit=64 (example-b)

```json
{"items": [{"sku": "mug-blue", "level": 98, "reserved": 2, "restockStatus": "NONE", "restockReason": ""}], "count": 1}
```

### GET /payments?prefix=pay-&take=0&credit=64 (example-c)

```json
{"items": [{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
            "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "amount": 20,
            "status": "PENDING", "reason": "", "orderCancelled": false, "settled": false}],
 "count": 1}
```

### GET /shipments?prefix=ship-&take=0&credit=64 (example-d)

```json
{"items": [{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
            "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
            "quantity": 2, "status": "CREATED", "reason": "", "paid": false, "orderCancelled": false}],
 "count": 1}
```

### GET /invoices?prefix=inv-&take=0&credit=64 (example-e)

```json
{"items": [{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
            "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
            "customer": "webhook-ada", "sku": "mug-blue", "amount": 20, "status": "PENDING",
            "number": "", "reason": "", "creditNoteId": "", "at": "2026-11-30T12:00:03.345Z"}],
 "count": 1}
```

### Watches: GET R/{id}/watch?updates=1&timeoutMs=10000

Each service serves one on its resource `R`: `/orders/{orderId}/watch` (`orders.WatchOrder`), `/stock/{sku}/watch`
(`stock.WatchStockLevel`), `/payments/{paymentId}/watch` (`payments.WatchPayment`), `/shipments/{shipmentId}/watch`
(`shipping.WatchShipment`), `/invoices/{invoiceId}/watch` (`billing.WatchInvoice`). It subscribes to the type with
the id, collects the initial result and then up to `updates` updates, and cancels the subscription, exactly as
`/subscribe/counter`: the same parameters, refusals and answers, **200** `{"initial", "updates", "complete"}` or an
error. An unknown order, payment, shipment or invoice is a 200 whose `initial.status` is `UNKNOWN`; an SKU never touched is a 200 whose `initial` is its initial level.

### GET /orders/{orderId}/watch?updates=1&timeoutMs=10000 (example-a)

```json
{"initial": {"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
             "quantity": 2, "amount": 20, "status": "PLACED", "reason": "", "detail": "", "dispatched": false,
             "refunded": false, "stockReleased": false, "shipmentCancelled": false,
             "invoiced": false, "invoiceStatus": "", "invoiceNumber": "", "creditNoteId": ""},
 "updates": [{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
              "quantity": 2, "amount": 20, "status": "CONFIRMED", "reason": "", "detail": "", "dispatched": false,
              "refunded": false, "stockReleased": false, "shipmentCancelled": false,
              "invoiced": false, "invoiceStatus": "", "invoiceNumber": "", "creditNoteId": ""}],
 "complete": true}
```

### GET /stock/{sku}/watch?updates=1&timeoutMs=10000 (example-b)

```json
{"initial": {"sku": "mug-blue", "level": 100, "reserved": 0, "restockStatus": "NONE", "restockReason": ""},
 "updates": [{"sku": "mug-blue", "level": 98, "reserved": 2, "restockStatus": "NONE", "restockReason": ""}],
 "complete": true}
```

### GET /payments/{paymentId}/watch?updates=1&timeoutMs=10000 (example-c)

```json
{"initial": {"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
             "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "amount": 20,
             "status": "PENDING", "reason": "", "orderCancelled": false, "settled": false},
 "updates": [{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
              "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "amount": 20,
              "status": "AUTHORIZED", "reason": "", "orderCancelled": false, "settled": false}],
 "complete": true}
```

### GET /shipments/{shipmentId}/watch?updates=1&timeoutMs=10000 (example-d)

```json
{"initial": {"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
             "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
             "quantity": 2, "status": "CREATED", "reason": "", "paid": false, "orderCancelled": false},
 "updates": [{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
              "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
              "quantity": 2, "status": "DISPATCHED", "reason": "", "paid": true, "orderCancelled": false}],
 "complete": true}
```

### GET /invoices/{invoiceId}/watch?updates=1&timeoutMs=10000 (example-e)

```json
{"initial": {"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
             "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
             "customer": "webhook-ada", "sku": "mug-blue", "amount": 20, "status": "PENDING",
             "number": "", "reason": "", "creditNoteId": "", "at": "2026-11-30T12:00:03.345Z"},
 "updates": [{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
              "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
              "customer": "webhook-ada", "sku": "mug-blue", "amount": 20, "status": "ISSUED",
              "number": "INV-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "reason": "", "creditNoteId": "", "at": "2026-11-30T12:00:04.345Z"}],
 "complete": true}
```

### GET /scatter/order-facts?orderId=ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17 (all five)

`examples.OrderFacts` `{orderId}` as a scatter-gather to every live instance of every service that serves it, with a
deadline of 3 seconds for the whole gather; it ends when every target answered, or at the deadline. A missing or blank
`orderId` is a 400. The answer is exactly as `/scatter/inventory`'s, **200** `{"parts", "failed", "timedOut"}`, each
part's `result` an `OrderFactsAnswer` exactly as the handler wrote it
([messages.md, examples.OrderFacts](messages.md#examplesorderfacts)); a gather with no target at all is a 503
`NO_HANDLER`. The example shows two of the five parts:

```json
{
  "parts": [
    {"service": "example-a", "instance": "0c2f6e1a-8d4b-4b7e-9a3c-5f1d2e3a4b5c",
     "result": {"service": "example-a", "instance": "1a2b3c4d5e6f",
                "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CONFIRMED",
                "facts": [{"type": "orders.OrderPlaced", "at": "2026-11-30T12:00:00.123Z"},
                          {"type": "orders.OrderConfirmed", "at": "2026-11-30T12:00:02.123Z"}]},
     "error": null},
    {"service": "example-b", "instance": "example-b-3f2a",
     "result": {"service": "example-b", "instance": "3f2a9c1d0b7e",
                "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "RESERVED",
                "facts": [{"type": "stock.StockReserved", "at": "2026-11-30T12:00:00.456Z"}]},
     "error": null}
  ],
  "failed": 0,
  "timedOut": 0
}
```

## GET /schedule

The built-in schedule: each service sends its own traffic, so that a sandbox nobody drives still shows topology,
traffic, the catalogue, events and dead letters on the hubs' dashboards. It is on by default (`make up`) and off under
`make quiet`, which the tests run under. Three variables set it, the same in every service:

| Variable | Default | Meaning |
|---|---|---|
| `EXAMPLES_SCHEDULE` | `on` | `on` or `off` |
| `EXAMPLES_SCHEDULE_MIN` | `30s` | the shortest wait before a round |
| `EXAMPLES_SCHEDULE_MAX` | `60s` | the longest wait before a round |

A duration is a whole number followed by `ms`, `s` or `m` (`500ms`, `2s`, `1m`). A blank variable counts as unset.
Any other value, or a minimum above the maximum, stops the service at startup with one line naming the variable,
`<VARIABLE>: <what is wrong>` (a minimum above the maximum names `EXAMPLES_SCHEDULE_MIN`).

While it is on, an instance waits until a hub has confirmed its registration, then runs **rounds** one after the
other, each after a wait drawn uniformly between the minimum and the maximum (the first round's too), from a
generator seeded with the instance's `instance`: several instances of a service each run their own schedule. A round
calls the same code as the HTTP endpoints named below, never the service's own HTTP API, in this order, and goes on
after a failed step. With `r` the round's number (from 1), `<run>` 6 lower-case hex characters drawn once when the
process starts (from the platform's random source, not from the seeded generator, so a restarted service never repeats
the values of its earlier runs: example-b's banners and their outcomes are keyed by them) and
`v` = `<service>-<run>-r<r>`, for example `example-b-3fa9c1-r7`:

| # | Step | What it does (as the endpoint) |
|---|---|---|
| 1 | `story.command` | the service's own story command, as in the table below |
| 2 | `story.query` | the service's own story query, as in the table below |
| 3 | `toy.command` | `POST /toy/command` with `v`; on `example-a` and `example-b` the value is `webhook-<v>` when `r % 4 == 0`, `poll-<v>` when `r % 4 == 1`, `topic-<v>` when `r % 4 == 2`, `v` otherwise, so the partner sagas run each way |
| 4 | `toy.query` | `GET /toy/query?value=<v>` |
| 5 | `ring.command` | `POST /ring/command` with `v` |
| 6 | `ring.query` | `GET /ring/query?value=<v>` |
| 7 | `inventory.scatter` | `GET /scatter/inventory?item=widget` |
| 8 | `facts.scatter` | `GET /scatter/order-facts?orderId=<v>` |
| 9 | `rows.stream` | `GET /stream/rows?count=20&credit=8` |
| 10 | `counter.subscribe` | `GET /subscribe/counter?name=<v>&updates=1&timeoutMs=5000`, with one `POST /counters/<v>/increment` of its own once the subscription is open; ok when the update of that increment (this instance's `service` and `instance`) arrives |
| 11 | `audit.note` | `POST /audit/notes` with key `v` and text `v`; when `r % 6 == 0` the text is `fail-<v>`, which parks a dead letter on every running service |

The story steps place each domain's traffic of [The story](#the-story), every id built from `v`. `s` is the story
value: `webhook-<v>` when `r % 4 == 0`, `poll-<v>` when `r % 4 == 1`, `topic-<v>` when `r % 4 == 2`, `v` otherwise.
No round makes a `crash-` value, and the only `silent-` one is `example-a`'s customer of `r % 7 == 5`:

| Service | `story.command` | `story.query` |
|---|---|---|
| `example-a` | `POST /orders` with `orderId` `v`, `quantity` 1, and by `r % 7`: 1 and 6, customer `v` and SKU `sku-<v>` (paid, invoiced and delivered); 2, customer `v` and SKU `out-<v>` (out of stock); 3, customer `declined-<v>` (declined); 4, customer `poll-<v>` (the slow partner; completes); 5, customer `silent-<v>` (the silent partner: the order ends on its payment deadline); 0, customer `noinvoice-<v>` (never invoiced: the order ends `CANCELLED`, `SHIPMENT_CANCELLED`, detail `NOT_INVOICED`, its invoice `VOIDED`); the SKU `sku-<v>` unless said | `GET /orders/<v>` |
| `example-b` | `POST /stock/<s>/reserve` `{"orderId": v, "quantity": 85}`: a fresh SKU falls to the low level, so every round starts a restock saga, the supplier answering by the SKU's prefix | `GET /stock/<s>` |
| `example-c` | `POST /payments` `{"paymentId": "pay-<v>", "orderId": v, "customer": s, "amount": 10}` | `GET /payments/pay-<v>` |
| `example-d` | `POST /shipments` `{"shipmentId": "ship-<v>", "orderId": v, "customer": s, "sku": "widget", "quantity": 1}` | `GET /shipments/ship-<v>` |
| `example-e` | `POST /invoices` `{"invoiceId": "inv-<v>", "orderId": v, "paymentId": "pay-<v>", "customer": s, "sku": "widget", "amount": 10}` | `GET /invoices/inv-<v>` |

`example-a`'s orders walk the outcomes of [messages.md, Outcomes by prefix](messages.md#outcomes-by-prefix); a
failing `audit` handler, the other outcome a round makes, is `audit.note`'s `fail-<v>` of `r % 6 == 0`, which parks a
dead letter on each of the five services. A shipment `example-d`'s schedule creates for an order nobody invoices
(`v` is no order of `example-a`'s) waits `INVOICE_DEADLINE` after its dispatch and is cancelled `NOT_INVOICED`.

A step is ok when the call succeeds as the endpoint would answer 200 (or 202): an order that the story cancels later
(out of stock, declined, the deadlines) is an ok `story.command`. In the sandbox `story.command` and `story.query` both
go through a hub. With one instance of a service both reach it; with several (`make scale`) the command reaches the
instance of its routing key and the query any instance, so a `story.query` of `example-a`, `example-c`, `example-d` or
`example-e` may fail with 404 `NOT_FOUND`, and one of `example-b` may answer another instance's level, when the hub sends it
elsewhere. Each round logs one line, `schedule round=<r> outcome=<ok|failed> failed=<the failed steps, comma-separated>`
(nothing after `failed=` when none failed). The service stops its schedule before it stops its hub connections: a round
in flight when the service stops is dropped, neither recorded nor logged.

`GET /schedule` answers the settings (`min` and `max` as given), the number of rounds run since the service started,
and the last round, `null` before the first. `at` is when the round started (UTC, milliseconds); `outcome` is `ok`
when every step was ok, else `failed`; `steps` are the eleven steps in the order above, each with `error` `null` when
it was ok, else a text for people (not normative).

```json
{"enabled": true, "min": "30s", "max": "60s", "rounds": 12,
 "last": {"round": 12, "at": "2026-11-30T10:00:00.000Z", "outcome": "failed",
          "steps": [{"step": "story.command", "ok": true, "error": null},
                    {"step": "story.query", "ok": true, "error": null},
                    {"step": "toy.command", "ok": true, "error": null},
                    {"step": "toy.query", "ok": true, "error": null},
                    {"step": "ring.command", "ok": false, "error": "NO_HANDLER: no handler registered for type examples.Shout"},
                    {"step": "ring.query", "ok": false, "error": "NO_HANDLER: no handler registered for type examples.Reverse"},
                    {"step": "inventory.scatter", "ok": true, "error": null},
                    {"step": "facts.scatter", "ok": true, "error": null},
                    {"step": "rows.stream", "ok": true, "error": null},
                    {"step": "counter.subscribe", "ok": true, "error": null},
                    {"step": "audit.note", "ok": true, "error": null}]}}
```

Under `make quiet`:

```json
{"enabled": false, "min": "30s", "max": "60s", "rounds": 0, "last": null}
```
