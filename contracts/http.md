# HTTP contract

The HTTP API that every example service serves, the same in every language: `example-a`, `example-b`, `example-c`
and `example-d`, on the host ports 8091, 8092, 8093 and 8094 by default (`EXAMPLE_A_PORT` … `EXAMPLE_D_PORT`). The
message types it sends and answers are in [messages.md](messages.md). The tests in `tests/` speak only this API.

Bodies are JSON (`content-type: application/json`) in both directions. A query parameter not given takes the value
shown in the path as its default, except `value` (`/ring/query`, `/toy/query`) and `name` (`/subscribe/counter`),
which are required, and the filters marked optional. A JSON example is given for every request body and every answer;
the values in them are examples.

Each service has a **neighbour**, the next one in the ring: `example-a` → `example-b` → `example-c` → `example-d` →
`example-a`.

## Errors

Every error answer has this body, except `POST /printer/webhook` (its answers have no body):

```json
{"error": "NO_HANDLER", "message": "no handler registered for type examples.Shout"}
```

| Status | `error` | When |
|---|---|---|
| 400 | `BAD_REQUEST` | a parameter or a body the service refuses: missing, blank, negative, not a number, not JSON |
| 403 | `PERMISSION_DENIED` | the hub's access control refuses the request |
| 404 | `NOT_FOUND` | no such resource (a dead letter, a postcard or banner outcome) |
| 409 | `CONFLICT` | the dead-letter administration is not available in the service's current mode |
| 502 | `HANDLER_ERROR` | the handler failed (`message` is the handler's message) |
| 502 | `CANCELLED`, `INVALID_REQUEST`, `UNAUTHENTICATED` | the hub ended a stream or a subscription, or refused the request |
| 503 | `NO_HANDLER`, `HANDLER_DISCONNECTED`, `RESOURCE_EXHAUSTED` | no instance serves the type, the instance went away, or its queue at the hub is full |
| 503 | `UNAVAILABLE` | the service has no connection to a hub |
| 504 | `TIMEOUT` | no answer in time |

For 502 to 504, `error` is the name of the hub's error code (`UNAVAILABLE` is the service's own), and `message` is the
message of the hub or of the handler.

## GET /info

What the service is and how it stands with the hub.

```json
{"service": "example-a", "language": "kotlin", "library": "snodra-messaging", "libraryVersion": "0.12.1",
 "instance": "1a2b3c4d5e6f", "neighbour": "example-b", "rejection": null}
```

| Field | Value |
|---|---|
| `service` | the service's name, `example-a` … `example-d` |
| `language` | `kotlin` (example-a), `rust` (example-b), `go` (example-c), `python` (example-d) |
| `library` | the name of the Snodra library the service is built on, as published (`snodra-messaging`; for Go its module path) |
| `libraryVersion` | that library's version, as resolved at build time |
| `instance` | this instance's host name (the container's `HOSTNAME`), as in the replies of the shared queries |
| `neighbour` | the next service in the ring |
| `rejection` | the message of the hub's last refusal of this service's `Register` since it started, or `null` |

## The ring and the toy

The toys are in [messages.md, The toys](messages.md#the-toys). Each service sends its neighbour's toy and its own:

| Service | `/ring/*` sends (to the neighbour) | `/toy/*` sends (to itself) |
|---|---|---|
| example-a | `examples.Shout`, `examples.Reverse` (`text`) | `examples.SendGreeting`, `examples.CountGreetings` (`name`) |
| example-b | `examples.RollDice`, `examples.CountRolls` (`player`) | `examples.Shout`, `examples.Reverse` (`text`) |
| example-c | `examples.FlipCoin`, `examples.CountFlips` (`caller`) | `examples.RollDice`, `examples.CountRolls` (`player`) |
| example-d | `examples.SendGreeting`, `examples.CountGreetings` (`name`) | `examples.FlipCoin`, `examples.CountFlips` (`caller`) |

The `value` becomes the one field of the message. A missing or blank `value` is a 400; a failed request answers as in
[Errors](#errors).

The answer of all four endpoints is `{"target", "type", "reply"}`: `target` is the service that owns the type (the
neighbour for `/ring/*`, the service itself for `/toy/*`), `type` the wire name sent, and `reply` the reply exactly as
received.

### POST /ring/command

Sends the neighbour's toy command. Request:

```json
{"value": "Ada"}
```

Answer of `example-a` (its neighbour is `example-b`):

```json
{"target": "example-b", "type": "examples.Shout", "reply": {"text": "ADA"}}
```

### GET /ring/query?value=Ada

Sends the neighbour's toy query. Answer of `example-a`:

```json
{"target": "example-b", "type": "examples.Reverse", "reply": {"text": "adA"}}
```

### POST /toy/command

Sends the service's own toy command to itself; the library answers it in-process when it can. Request:

```json
{"value": "Ada"}
```

Answer of `example-c`:

```json
{"target": "example-c", "type": "examples.RollDice", "reply": {"player": "Ada", "value": 4}}
```

### GET /toy/query?value=Ada

Sends the service's own toy query to itself. Answer of `example-c`:

```json
{"target": "example-c", "type": "examples.CountRolls", "reply": {"player": "Ada", "count": 1}}
```

## GET /events/seen?type=&contains=

The toy events (`examples.GreetingDelivered`, `examples.TextShouted`, `examples.TextReversed`, `examples.DiceRolled`,
`examples.CoinFlipped`) that this instance's `default` processor handled, newest last. The instance keeps the last 200
in memory; the filters apply to those.

- `type` (optional): only events of exactly this type.
- `contains` (optional): only events with a string value in their payload that contains this text, ignoring case.

Each `payload` is the event's JSON as received. Answer of `GET /events/seen?contains=ada`:

```json
[
  {"type": "examples.GreetingDelivered",
   "payload": {"id": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "name": "Ada", "at": "2026-11-30T12:00:00.123Z"}},
  {"type": "examples.TextShouted", "payload": {"text": "ADA", "at": "2026-11-30T12:00:01.456Z"}}
]
```

## Shared queries

### GET /inventory?item=widget

`examples.Inventory` as a point query: one instance of any service answers. A blank `item` is a 400. Answer, the
`InventoryLevel`:

```json
{"service": "example-b", "instance": "3f2a9c1d0b7e", "item": "widget", "count": 3, "answered": 12}
```

### GET /scatter/inventory?item=widget&maxResults=0

`examples.Inventory` as a scatter-gather to every instance that serves it, with a deadline of 3 seconds for the whole
gather. `maxResults` 0 waits for every target; above 0 the hub ends the gather after that many parts. A blank `item`
or a negative `maxResults` is a 400.

The answer lists the parts in the order they arrived. A part has either a `result` (the `InventoryLevel`) or an
`error` (`code` is the hub's error code name), the other one `null`. `failed` counts the parts with an error,
`timedOut` the targets that had not answered by the deadline (they have no part). A gather with failed parts is still a
200.

```json
{
  "parts": [
    {"service": "example-a", "instance": "1a2b3c4d5e6f",
     "result": {"service": "example-a", "instance": "1a2b3c4d5e6f", "item": "widget", "count": 7, "answered": 4},
     "error": null},
    {"service": "example-c", "instance": "9d8e7f6a5b4c", "result": null,
     "error": {"code": "HANDLER_DISCONNECTED", "message": "the instance closed its stream before replying"}}
  ],
  "failed": 1,
  "timedOut": 0
}
```

### GET /stream/rows?count=10&credit=64&maxResults=0&take=0&failAt=0

Streams `examples.Rows` `{count, failAt}` from one instance of any service and collects the whole stream, then
answers.

| Parameter | Meaning | Refused (400) |
|---|---|---|
| `count` | rows asked for | below 0 |
| `credit` | the credit window: how many rows may be in flight before the collector grants more | below 1 |
| `maxResults` | above 0, the hub ends the stream after that many rows (the handler is cancelled) | below 0 |
| `take` | above 0, the collector cancels the stream itself after that many rows (a client-side cancel) | below 0 |
| `failAt` | above 0, the handler fails on that row | below 0 |

The stream's idle timeout is 5 seconds: the hub ends it with `TIMEOUT` when no row arrives within it. The answer is the
rows in the order they arrived, their number, and the service that streamed them (`null` when there are none):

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

A stream that fails (`failAt`) answers 502 with the handler's error; the rows streamed before are not returned:

```json
{"error": "HANDLER_ERROR", "message": "Rows failed at row 3"}
```

### GET /subscribe/counter?name=visits&updates=1&timeoutMs=10000

Subscribes to `examples.WatchCounter` `{name}`, collects the initial result and then up to `updates` updates, and
cancels the subscription, in every case (also on an error). `timeoutMs` bounds the wait for the initial result and,
separately, the wait for the updates; when the second runs out, the updates that arrived are returned. A blank `name`,
a negative `updates` or a `timeoutMs` below 1 is a 400.

`complete` is `true` when all the `updates` asked for arrived (also when 0 were asked for), else `false`:

```json
{
  "initial": {"service": "example-a", "instance": "1a2b3c4d5e6f", "name": "visits", "value": 0},
  "updates": [
    {"service": "example-a", "instance": "1a2b3c4d5e6f", "name": "visits", "value": 1}
  ],
  "complete": true
}
```

No initial result in time is a 504 `TIMEOUT`.

### POST /counters/{name}/increment

Adds one to this instance's own counter `name` and emits the change (`CounterChanged`) to every subscription of that
name this instance serves. No request body. A blank `name` is a 400. Answer, the `Counter` with the new value:

```json
{"service": "example-a", "instance": "1a2b3c4d5e6f", "name": "visits", "value": 1}
```

### GET /subscribe/open

`examples.OpenSubscriptions` `{"scope": "all"}` as a scatter-gather to every instance that serves it, with a deadline
of 3 seconds. The answer is the list of `SubscriptionCount`, one per instance that answered, in the order they arrived;
the instances that failed or did not answer in time are left out.

```json
[
  {"service": "example-a", "instance": "1a2b3c4d5e6f", "open": 1},
  {"service": "example-b", "instance": "3f2a9c1d0b7e", "open": 0},
  {"service": "example-c", "instance": "9d8e7f6a5b4c", "open": 0},
  {"service": "example-d", "instance": "7c6b5a4d3e2f", "open": 0}
]
```

## Audit

The service's `audit` processor and the administration of its dead letters. Every service's processor consumes every
service's `examples.AuditNote` ([messages.md](messages.md#examplesauditnote)), so a note published on one service is
handled, or parked as a dead letter, by every running service.

The handler fails on a note whose `text` starts with `fail-`, always, and on one whose `text` starts with `poison` while
the failure switch is on. A failed note becomes a dead letter; the later notes of its key are parked behind it
(`SEQUENCED`) while other keys flow.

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

Turns the failure switch on or off (`on` is `true` or `false`; anything else is a 400). Answer:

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

The resets of the `audit` processor that replayed something, in order, as its reset handler saw them before the
replay. `target` is `earliest`, `latest`, `timestamp <epoch milliseconds>` or `offsets {<partition>=<offset>, …}`; a
range is the offsets `from <= offset < until` of `partition`:

```json
[{"operationId": "op-1", "target": "earliest", "ranges": [{"partition": 0, "from": 0, "until": 9}]}]
```

### GET /audit/dead-letters?processor=&limit=100

The dead letters of `processor` (optional: of every processor of the service), at most `limit` (at least 1). An
unknown processor or a `limit` below 1 or not a number is a 400.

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
| `error` | `<error type>: <message>` |
| `blockedBy` | for `SEQUENCED`, the letter it waits behind, else `null` |

### GET /audit/dead-letters/count?processor=

How many dead letters `processor` has (optional: every processor of the service):

```json
{"count": 2}
```

### POST /audit/dead-letters/{id}/retry

Retries one letter once. Answer, what the retry did:

```json
{"result": "Failed", "detail": "IllegalStateException: the note fail-1 fails on purpose"}
```

| `result` | Meaning | `detail` |
|---|---|---|
| `Retried` | the handler ran and the letter is deleted | `null` |
| `Duplicate` | the handler had already run; the letter is deleted | `null` |
| `Failed` | the handler failed again; the letter stays with one more attempt | the failure |
| `Blocked` | an earlier letter of its key is still parked: retry that one first | the id of that letter |
| `Skipped` | the letter is of another version of its type than the processor consumes; it is deleted | `letter is version <n>, the processor consumes version <m>` |
| `NotRetriable` | an `INVALID` letter: discard it | `null` |
| `NotFound` | no such letter | `null` |

### POST /audit/dead-letters/retry-all?processor=audit

Retries every letter of `processor`, key by key in order. Answer, the letters retried (or found duplicate), failed
again, still blocked behind a failure, and skipped (`INVALID`, gone, or of another version):

```json
{"retried": 0, "failed": 1, "blocked": 1, "skipped": 0}
```

### DELETE /audit/dead-letters/{id}

Discards one letter: 200 with no body; 404 when there is no such letter.

## Partner sagas (example-a, example-b)

Only `example-a` (the postcard saga) and `example-b` (the banner saga) serve these. The sagas and their message types
are in [messages.md, Partner sagas](messages.md#partner-sagas): a greeting sent to `example-a` gets a postcard, a shout
sent to `example-b` gets a banner, and the prefix of the name (`webhook-`, `topic-`, `poll-`, `silent-`, `crash-`)
decides how `fake-partner` answers.

### POST /printer/webhook

`fake-partner` tells the service a job is printed. The request must carry the shared webhook secret, either as the
header `X-Snodra-Webhook-Secret: <secret>` or as `X-Snodra-Signature: sha256=<hex>`, the lowercase hexadecimal
HMAC-SHA256 of the raw body keyed by the secret. Request:

```json
{"deliveryId": "printed-banner-webhook-ada", "jobId": "banner-webhook-ada", "name": "webhook-ada"}
```

`deliveryId` is the partner's id of the delivery: the service applies a delivery once, however often it is sent.
`example-a` turns it into `examples.PostcardPrinted{jobId, name}`, `example-b` into `examples.BannerPrinted{jobId,
text}` (`text` is `name`).

The answers have no body: **200** for a new and for a repeated delivery, **401** for a missing or wrong secret or
signature, **400** for a body that is no notification, **500** for any other failure (the partner retries).

### GET /postcards/{jobId} (example-a)

How the postcard of `jobId` (the greeting's `id`) ended: `status` `PRINTED` (`reason` `null`), or `FAILED` with its
`reason` (`TIMEOUT`, or the failure of a command the saga sent, such as `UNKNOWN_OUTCOME`). 404 while the postcard is
in flight or for an unknown job.

```json
{"jobId": "6f1c2b9e-4a7d-4e2f-9b1a-2c3d4e5f6a7b", "status": "PRINTED", "reason": null}
```

```json
{"jobId": "0b9a8c7d-6e5f-4a3b-2c1d-0e9f8a7b6c5d", "status": "FAILED", "reason": "TIMEOUT"}
```

### GET /banners/{jobId} (example-b)

How the banner of `jobId` (`banner-` followed by the shouted text in lower case) ended: `status` `PRINTED`, with no
`reason` field, or `FAILED` with its `reason`. 404 while the banner is in flight or for an unknown job.

```json
{"jobId": "banner-webhook-ada", "status": "PRINTED"}
```

```json
{"jobId": "banner-silent-ada", "status": "FAILED", "reason": "TIMEOUT"}
```

## GET /schedule

Defined together with the built-in schedule; not part of this version of the contract.
