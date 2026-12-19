# Message contracts

<!--
  tests/test_contracts.py parses this file. Keep, exactly:
  - the table under "## Types": its header row, one row per type, the columns in that order;
  - one heading per type, titled with the type name, which the row's Example link points to;
  - under that heading, the JSON blocks tagged after the language: `json payload` (every type), `json reply`
    (a command or a point query), `json item` (a streaming query), `json initial` and `json update` (a subscription
    query). A type with schema files has its blocks validated against them.
-->

The message types of the five example services (`example-a`, `example-b`, `example-c`, `example-d`, `example-e`): their wire
names, kinds, owners, JSON fields and replies, the toys, the shared queries, the partner sagas and the order story.
Every service implements exactly these. The HTTP side of the services is in [http.md](http.md).

## Conventions

- **Field names** are the JSON names on the wire, as written here, in every language.
- **Versions.** Every type is version 1. The reply, item, initial and update types have **no message-type name** (they
  are plain structures; their names in this page are documentation only), so the response document of a request type
  is titled `<request type>.Response`, version 1.
- **Values.** `at` is an RFC 3339 timestamp in UTC with a trailing `Z` (fractional seconds allowed, any number of
  digits): `"2026-11-30T12:00:00.123Z"`. Counts, values, row numbers and poll attempts are integers. Every other field
  is a string, except in the order story, whose integers, flags and lists are named in
  [The story: values](#the-story-values).
- **A sender writes every field**, optional ones included: `Rows.failAt` is `0` when no row should fail,
  `OpenSubscriptions.scope` is `"all"`.
- **`service`** in a reply is the answering service's name (`example-a` … `example-e`); **`instance`** is the answering
  instance's host name (the container's `HOSTNAME`, `local` when there is none).
- **Text rules.** Upper case changes the ASCII letters `a`-`z` to `A`-`Z` and leaves every other character as it is
  (`"straße-é"` → `"STRAßE-é"`); reversing reverses the Unicode code points; `len(x)` counts Unicode code points. The
  tests use ASCII values only.
- **Counts are per instance and in memory**: lost on restart, and with several instances of one service a count
  query answers for the instance it reaches. So is the order story's state ([The story](#the-story)).
- **Events** go to the event store's default source; an event that reports a partner's answer (`…Printed`,
  `stock.SupplierDelivered`, `payments.GatewayAnswered`, `shipping.LabelReady`, `billing.InvoiceReady`) is written there only by its poll
  handler: a notification on the webhook or the reply topic applies inside the service and is not published. See
  their sections. Each service consumes the six toy events and the nineteen story events in its `default`
  processor and `examples.AuditNote` in its `audit` processor. The key of each event is given with the type.

## Which types have schema files

A hub with its schema catalogue on refuses a service whose contract for a type is live with another schema, and two
libraries never generate the same document. So services in different languages that **declare** one type must declare
the same checked-in schema for it (the library-author page *Message contracts*, "Services in different languages").
A service declares a contract for every command and query type it **handles**, and an event contract for every event
type it **consumes**; a sender and a publisher declare nothing.

**The rule applied here: a type has schema files when more than one service declares it.** That is:

- the five shared queries, which all five services serve: `<type>.json` (the payload) and `<type>.response.json`
  (the response: the reply, the stream item, or the subscription's initial and update together under `$defs`);
- the six toy events, `examples.AuditNote` and the nineteen story events, which all five services consume:
  `<type>.json`.

The toy commands and queries and the story's commands and queries are handled by their owner only (another service
sends them by wire name and declares nothing), and the sagas' private types are handled and consumed only by the saga's
own service, so they have none; each library generates their documents.

The files are in [schemas/](schemas/), and **the checked-in bytes are canonical**: every service declares each file as
its override for the type exactly as it is here, byte for byte (a copy in its build, checked by its tests against this
directory), never reformatted or regenerated. Through its library:

| Library | Payload or event document | Response document |
|---|---|---|
| Kotlin | the classpath resource `snodra/schemas/<type>.v1.schema.json` | `snodra/schemas/<type>.Response.v1.schema.json` |
| Rust | `schema = include_str!(..)` in `message_type!` | `response_schema = include_str!(..)` |
| Go | `JSONSchema() []byte` on the type | `ResponseJSONSchema() []byte` on the request type |
| Python | `message_type(..., schema=...)` | `message_type(..., response_schema=...)` |
| TypeScript | `message(..., { schema })` | `message(..., { responseSchema })` |

## Types

Kind: `command`, `query` (a point query), `streaming query`, `subscription query` or `event`, and `shared query`,
`shared streaming query`, `shared subscription query` for a query all five services serve. Owner: the service that
handles a command or query (`all five` for a shared one), or the service that publishes an event. Declared by: the
services that declare it to the hub (handle it, or consume the event). Shared schema: `yes` when more than one service
declares it.

| Type | Kind | Owner | Declared by | Shared schema | Schema files | Example |
|---|---|---|---|---|---|---|
| `examples.SendGreeting` | command | example-a | example-a | no | – | [example](#examplessendgreeting) |
| `examples.CountGreetings` | query | example-a | example-a | no | – | [example](#examplescountgreetings) |
| `examples.GreetingDelivered` | event | example-a | all five | yes | `examples.GreetingDelivered.json` | [example](#examplesgreetingdelivered) |
| `examples.Shout` | command | example-b | example-b | no | – | [example](#examplesshout) |
| `examples.Reverse` | query | example-b | example-b | no | – | [example](#examplesreverse) |
| `examples.TextShouted` | event | example-b | all five | yes | `examples.TextShouted.json` | [example](#examplestextshouted) |
| `examples.TextReversed` | event | example-b | all five | yes | `examples.TextReversed.json` | [example](#examplestextreversed) |
| `examples.RollDice` | command | example-c | example-c | no | – | [example](#examplesrolldice) |
| `examples.CountRolls` | query | example-c | example-c | no | – | [example](#examplescountrolls) |
| `examples.DiceRolled` | event | example-c | all five | yes | `examples.DiceRolled.json` | [example](#examplesdicerolled) |
| `examples.FlipCoin` | command | example-d | example-d | no | – | [example](#examplesflipcoin) |
| `examples.CountFlips` | query | example-d | example-d | no | – | [example](#examplescountflips) |
| `examples.CoinFlipped` | event | example-d | all five | yes | `examples.CoinFlipped.json` | [example](#examplescoinflipped) |
| `examples.CheckPalindrome` | command | example-e | example-e | no | – | [example](#examplescheckpalindrome) |
| `examples.CountPalindromes` | query | example-e | example-e | no | – | [example](#examplescountpalindromes) |
| `examples.PalindromeChecked` | event | example-e | all five | yes | `examples.PalindromeChecked.json` | [example](#examplespalindromechecked) |
| `examples.Inventory` | shared query | all five | all five | yes | `examples.Inventory.json`, `examples.Inventory.response.json` | [example](#examplesinventory) |
| `examples.Rows` | shared streaming query | all five | all five | yes | `examples.Rows.json`, `examples.Rows.response.json` | [example](#examplesrows) |
| `examples.WatchCounter` | shared subscription query | all five | all five | yes | `examples.WatchCounter.json`, `examples.WatchCounter.response.json` | [example](#exampleswatchcounter) |
| `examples.OpenSubscriptions` | shared query | all five | all five | yes | `examples.OpenSubscriptions.json`, `examples.OpenSubscriptions.response.json` | [example](#examplesopensubscriptions) |
| `examples.AuditNote` | event | all five | all five | yes | `examples.AuditNote.json` | [example](#examplesauditnote) |
| `examples.PrintPostcard` | command | example-a | example-a | no | – | [example](#examplesprintpostcard) |
| `examples.PollPrintJob` | command | example-a | example-a | no | – | [example](#examplespollprintjob) |
| `examples.PostcardPrinted` | event | example-a | example-a | no | – | [example](#examplespostcardprinted) |
| `examples.PostcardFailed` | event | example-a | example-a | no | – | [example](#examplespostcardfailed) |
| `examples.PrintBanner` | command | example-b | example-b | no | – | [example](#examplesprintbanner) |
| `examples.PollBannerJob` | command | example-b | example-b | no | – | [example](#examplespollbannerjob) |
| `examples.BannerPrinted` | event | example-b | example-b | no | – | [example](#examplesbannerprinted) |
| `examples.BannerFailed` | event | example-b | example-b | no | – | [example](#examplesbannerfailed) |
| `orders.PlaceOrder` | command | example-a | example-a | no | – | [example](#ordersplaceorder) |
| `orders.CancelOrder` | command | example-a | example-a | no | – | [example](#orderscancelorder) |
| `orders.ConfirmOrder` | command | example-a | example-a | no | – | [example](#ordersconfirmorder) |
| `orders.CompleteOrder` | command | example-a | example-a | no | – | [example](#orderscompleteorder) |
| `orders.GetOrder` | query | example-a | example-a | no | – | [example](#ordersgetorder) |
| `orders.ListOrders` | streaming query | example-a | example-a | no | – | [example](#orderslistorders) |
| `orders.WatchOrder` | subscription query | example-a | example-a | no | – | [example](#orderswatchorder) |
| `orders.OrderPlaced` | event | example-a | all five | yes | `orders.OrderPlaced.json` | [example](#ordersorderplaced) |
| `orders.OrderConfirmed` | event | example-a | all five | yes | `orders.OrderConfirmed.json` | [example](#ordersorderconfirmed) |
| `orders.OrderCancelled` | event | example-a | all five | yes | `orders.OrderCancelled.json` | [example](#ordersordercancelled) |
| `orders.OrderCompleted` | event | example-a | all five | yes | `orders.OrderCompleted.json` | [example](#ordersordercompleted) |
| `stock.ReserveStock` | command | example-b | example-b | no | – | [example](#stockreservestock) |
| `stock.ReleaseStock` | command | example-b | example-b | no | – | [example](#stockreleasestock) |
| `stock.Restock` | command | example-b | example-b | no | – | [example](#stockrestock) |
| `stock.GetStockLevel` | query | example-b | example-b | no | – | [example](#stockgetstocklevel) |
| `stock.ListStock` | streaming query | example-b | example-b | no | – | [example](#stockliststock) |
| `stock.WatchStockLevel` | subscription query | example-b | example-b | no | – | [example](#stockwatchstocklevel) |
| `stock.StockReserved` | event | example-b | all five | yes | `stock.StockReserved.json` | [example](#stockstockreserved) |
| `stock.StockReleased` | event | example-b | all five | yes | `stock.StockReleased.json` | [example](#stockstockreleased) |
| `stock.StockRestocked` | event | example-b | all five | yes | `stock.StockRestocked.json` | [example](#stockstockrestocked) |
| `stock.StockLow` | event | example-b | all five | yes | `stock.StockLow.json` | [example](#stockstocklow) |
| `stock.OrderFromSupplier` | command | example-b | example-b | no | – | [example](#stockorderfromsupplier) |
| `stock.PollSupplier` | command | example-b | example-b | no | – | [example](#stockpollsupplier) |
| `stock.SupplierDelivered` | event | example-b | example-b | no | – | [example](#stocksupplierdelivered) |
| `stock.RestockFailed` | event | example-b | example-b | no | – | [example](#stockrestockfailed) |
| `payments.AuthorizePayment` | command | example-c | example-c | no | – | [example](#paymentsauthorizepayment) |
| `payments.CapturePayment` | command | example-c | example-c | no | – | [example](#paymentscapturepayment) |
| `payments.RefundPayment` | command | example-c | example-c | no | – | [example](#paymentsrefundpayment) |
| `payments.GetPayment` | query | example-c | example-c | no | – | [example](#paymentsgetpayment) |
| `payments.ListPayments` | streaming query | example-c | example-c | no | – | [example](#paymentslistpayments) |
| `payments.WatchPayment` | subscription query | example-c | example-c | no | – | [example](#paymentswatchpayment) |
| `payments.PaymentAuthorized` | event | example-c | all five | yes | `payments.PaymentAuthorized.json` | [example](#paymentspaymentauthorized) |
| `payments.PaymentDeclined` | event | example-c | all five | yes | `payments.PaymentDeclined.json` | [example](#paymentspaymentdeclined) |
| `payments.PaymentCaptured` | event | example-c | all five | yes | `payments.PaymentCaptured.json` | [example](#paymentspaymentcaptured) |
| `payments.PaymentRefunded` | event | example-c | all five | yes | `payments.PaymentRefunded.json` | [example](#paymentspaymentrefunded) |
| `payments.PaymentRequested` | event | example-c | example-c | no | – | [example](#paymentspaymentrequested) |
| `payments.SubmitToGateway` | command | example-c | example-c | no | – | [example](#paymentssubmittogateway) |
| `payments.PollGateway` | command | example-c | example-c | no | – | [example](#paymentspollgateway) |
| `payments.GatewayAnswered` | event | example-c | example-c | no | – | [example](#paymentsgatewayanswered) |
| `shipping.CreateShipment` | command | example-d | example-d | no | – | [example](#shippingcreateshipment) |
| `shipping.CancelShipment` | command | example-d | example-d | no | – | [example](#shippingcancelshipment) |
| `shipping.MarkDelivered` | command | example-d | example-d | no | – | [example](#shippingmarkdelivered) |
| `shipping.GetShipment` | query | example-d | example-d | no | – | [example](#shippinggetshipment) |
| `shipping.ListShipments` | streaming query | example-d | example-d | no | – | [example](#shippinglistshipments) |
| `shipping.WatchShipment` | subscription query | example-d | example-d | no | – | [example](#shippingwatchshipment) |
| `shipping.ShipmentCreated` | event | example-d | all five | yes | `shipping.ShipmentCreated.json` | [example](#shippingshipmentcreated) |
| `shipping.ShipmentDispatched` | event | example-d | all five | yes | `shipping.ShipmentDispatched.json` | [example](#shippingshipmentdispatched) |
| `shipping.ShipmentDelivered` | event | example-d | all five | yes | `shipping.ShipmentDelivered.json` | [example](#shippingshipmentdelivered) |
| `shipping.ShipmentCancelled` | event | example-d | all five | yes | `shipping.ShipmentCancelled.json` | [example](#shippingshipmentcancelled) |
| `shipping.RequestLabel` | command | example-d | example-d | no | – | [example](#shippingrequestlabel) |
| `shipping.PollCarrier` | command | example-d | example-d | no | – | [example](#shippingpollcarrier) |
| `shipping.LabelReady` | event | example-d | example-d | no | – | [example](#shippinglabelready) |
| `billing.IssueInvoice` | command | example-e | example-e | no | – | [example](#billingissueinvoice) |
| `billing.VoidInvoice` | command | example-e | example-e | no | – | [example](#billingvoidinvoice) |
| `billing.CreditInvoice` | command | example-e | example-e | no | – | [example](#billingcreditinvoice) |
| `billing.GetInvoice` | query | example-e | example-e | no | – | [example](#billinggetinvoice) |
| `billing.ListInvoices` | streaming query | example-e | example-e | no | – | [example](#billinglistinvoices) |
| `billing.WatchInvoice` | subscription query | example-e | example-e | no | – | [example](#billingwatchinvoice) |
| `billing.InvoiceIssued` | event | example-e | all five | yes | `billing.InvoiceIssued.json` | [example](#billinginvoiceissued) |
| `billing.InvoiceVoided` | event | example-e | all five | yes | `billing.InvoiceVoided.json` | [example](#billinginvoicevoided) |
| `billing.CreditNoteIssued` | event | example-e | all five | yes | `billing.CreditNoteIssued.json` | [example](#billingcreditnoteissued) |
| `billing.InvoiceRequested` | event | example-e | example-e | no | – | [example](#billinginvoicerequested) |
| `billing.InvoiceReady` | event | example-e | example-e | no | – | [example](#billinginvoiceready) |
| `billing.InvoiceFailed` | event | example-e | example-e | no | – | [example](#billinginvoicefailed) |
| `billing.SubmitInvoice` | command | example-e | example-e | no | – | [example](#billingsubmitinvoice) |
| `billing.PollInvoice` | command | example-e | example-e | no | – | [example](#billingpollinvoice) |
| `examples.OrderFacts` | shared query | all five | all five | yes | `examples.OrderFacts.json`, `examples.OrderFacts.response.json` | [example](#examplesorderfacts) |

No message increments a counter: a command has one owner and the counter is served by all five, so each service
increments its own counter over HTTP (`POST /counters/{name}/increment`).

## The toys

Each service owns one toy: a command that publishes an event and a query. Its neighbour sends both by wire name
(`example-a` → `example-b` → `example-c` → `example-d` → `example-e` → `example-a`); its value field is what `POST /ring/command`
and `POST /toy/command` take as `value`. A blank value is refused before anything is sent.

| Owner | Command, reply | Query, reply | Event | Value field |
|---|---|---|---|---|
| example-a | `SendGreeting` → `GreetingAccepted` | `CountGreetings` → `GreetingCount` | `GreetingDelivered` | `name` |
| example-b | `Shout` → `Shouted` | `Reverse` → `Reversed` | `TextShouted`, `TextReversed` | `text` |
| example-c | `RollDice` → `Roll` | `CountRolls` → `RollCount` | `DiceRolled` | `player` |
| example-d | `FlipCoin` → `Flip` | `CountFlips` → `FlipCount` | `CoinFlipped` | `caller` |
| example-e | `CheckPalindrome` → `Palindrome` | `CountPalindromes` → `PalindromeCount` | `PalindromeChecked` | `word` |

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

### examples.CheckPalindrome

Command owned by `example-e`: replies `Palindrome{word, palindrome}` with `palindrome` `true` when `word` equals its
reverse (Unicode code points, see [Conventions](#conventions)), counts one check for `word`, and publishes
`examples.PalindromeChecked` keyed by `word`. No partner saga starts from it.

```json payload
{"word": "level"}
```

```json reply
{"word": "level", "palindrome": true}
```

### examples.CountPalindromes

Query owned by `example-e`: how many `CheckPalindrome` for `word` this instance handled. Reply
`PalindromeCount{word, count}`.

```json payload
{"word": "level"}
```

```json reply
{"word": "level", "count": 1}
```

### examples.PalindromeChecked

Event published by `example-e` while handling `CheckPalindrome`, keyed by `word`; `palindrome` is the reply's.

```json payload
{"word": "level", "palindrome": true, "at": "2026-11-30T12:00:00.123Z"}
```

## Shared queries

All five services serve these types (registered as shared), so a point query reaches one instance of any of them
and a scatter-gather asks every instance of all of them.

### examples.Inventory

Shared query: how many of `item` the answering instance holds. Reply `InventoryLevel{service, instance, item, count,
answered}`: `count` is fixed per service (`example-a` 7, `example-b` 3, `example-c` 5, `example-d` 9, `example-e` 4) and `answered`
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
settings and the timings are in [partner.md](partner.md). The order story's restock, payment, shipment and invoicing
sagas use the same partner as supplier, payment gateway, carrier and invoicing/tax authority
([The story's sagas](#the-storys-sagas)).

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

## The story

An order story across the five services. `example-a` takes orders (`orders`), `example-b` keeps the stock
(`stock`), `example-c` takes payments (`payments`), `example-d` ships them (`shipping`), `example-e` invoices them
(`billing`). Each domain has commands, a point query, a streaming query and a subscription query, handled by the owner
only (another service sends them by wire name and declares nothing), and events, which **all five services consume**
([Plain event handlers](#plain-event-handlers)). One saga in each service drives its part: `orders.Fulfilment` takes an
order through stock, payment and shipping and compensates when a step fails; the restock, payment, shipment and
invoicing sagas get their answer from `fake-partner` playing the supplier, the payment gateway, the carrier and the
invoicing/tax authority: the same partner protocol ([partner.md](partner.md)), where "printed" reads "done". The shared
query `examples.OrderFacts` asks every instance what it knows of an order. The HTTP side is in
[http.md, The story](http.md#the-story).

**The story's state is per instance and in memory**, like the counts: orders, stock levels, reservations, payments,
shipments, invoices and the facts of `examples.OrderFacts` are lost on restart. The sagas send every command of an order with the
order's `orderId` as routing key; the restock saga's commands, which belong to no order, carry the `sku`. With several
instances of a service, an order's state may sit on another instance than the one a query or a command reaches: a
command of a routing key reaches the same instance through either hub, a point query any instance (the hub ignores a
query's key); no test runs the story on more than one instance of a service.

## The story: values

Fixed constants, the same in every service (not settings):

| Name | Value | Meaning |
|---|---|---|
| `INITIAL_STOCK` | 100, or 0 for an SKU that starts with `out-` | the level of an SKU the instance has not touched before |
| `LOW_LEVEL` | 20 | a reservation that leaves the level at this or less asks for a restock (`stock.StockLow`) |
| `RESTOCK_QUANTITY` | 100 | what a delivered restock adds |
| `UNIT_PRICE` | 10 | an order's `amount` is `quantity × 10` |
| `PAYMENT_DEADLINE` | 20 s | from `orders.OrderPlaced` to `payments.PaymentAuthorized`, in `orders.Fulfilment` |
| `PARTNER_TIMEOUT` | 30 s | what the restock, payment, shipment and invoicing sagas give the partner, from their start |
| `POLL_EVERY` | 2 s | how often a saga polls the partner |
| `DELIVERY_TIME` | 3 s | from `shipping.ShipmentDispatched`, once the order is invoiced, to `shipping.MarkDelivered` |
| `INVOICE_DEADLINE` | 15 s | from `shipping.LabelReady` to `billing.InvoiceIssued`, in `shipping.Shipment`; past it the shipment is cancelled `NOT_INVOICED` |

**Ids.** The caller gives the ids: an order's `orderId` (made as `ord-<uuid>` by `POST /orders` when the request has
none); the payment of an order is `pay-<orderId>`, its shipment `ship-<orderId>` (`orders.Fulfilment` sends them so; the
HTTP side makes them so when the request has none), its invoice `inv-<orderId>` (`example-e`'s handler of
`payments.PaymentCaptured` sends it so; `POST /invoices` makes it so when the request has none), the invoice's
`number` `INV-<orderId>` and its credit note `cn-<orderId>`. `example-b` makes each `restockId` (a random UUID). A command
repeated with an id already known changes nothing and publishes nothing; its section says what it answers.
`stock.Restock` has no id: a repeat adds again ([stock.Restock](#stockrestock)).

**A failed publish.** A command whose event cannot be published takes its change back and answers the retryable
failure: a saga's relay sends it again. "Takes back" means the fact of the event goes, and the status or quantity the
command changed is restored while it is still the one the command set (a stock level never goes below 0: a release or
a restock whose units another order reserved meanwhile stands without its event, and a repeat finds nothing to
release, or adds again); the retryable failure is the library's
retryable marker, which a caller sees as `HANDLER_ERROR` ([http.md](http.md#the-story): a 502). When only the
`stock.StockLow` of a `stock.ReserveStock` cannot be published, the reservation happened (its `stock.StockReserved` is
out), so the command answers its reply, a success; only the restock order is taken back (the SKU's restock status,
reason and id are again what they were before) and the failure is logged, and the next reservation that leaves the
level low asks for a restock again. Likewise
`example-b`'s handler of `orders.OrderCancelled` takes its release back when `stock.StockReleased` cannot be published,
and fails, so the event is handled again.

**Fields.** Every field of the story's types is a string, except:

- integers: `quantity`, `amount`, `level`, `reserved`, `attempt`;
- booleans (the flags): `released`, `dispatched`, `refunded`, `stockReleased`, `shipmentCancelled`, `orderCancelled`,
  `settled`, `paid`, `invoiced`;
- `facts` (of `examples.OrderFacts`): a list of objects `{type, at}`;
- `at`: a timestamp, as in [Conventions](#conventions).

**Keys.** Every event of an order is keyed by `orderId`; `stock.StockRestocked`, `stock.StockLow`,
`stock.SupplierDelivered` and `stock.RestockFailed` by `sku`; `payments.GatewayAnswered` by `paymentId`;
`shipping.LabelReady` by `shipmentId`; `billing.InvoiceReady` by `invoiceId` (every other billing event by `orderId`).

**Statuses.**

| Of | Values | Final |
|---|---|---|
| an order (`Order.status`) | `PLACED`, `CONFIRMED`, `COMPLETED`, `CANCELLED` | `COMPLETED`, `CANCELLED` |
| a reservation (example-b's view of an order) | `RESERVED`, `RELEASED`, `COMMITTED` | `RELEASED`, `COMMITTED` |
| an SKU's restock (`StockLevel.restockStatus`) | `NONE`, `ORDERED`, `DELIVERED`, `FAILED` | none: a later `stock.StockLow` makes it `ORDERED` again ([Failing a restock](#the-storys-sagas) says when a restock may set `FAILED`) |
| a payment (`Payment.status`) | `PENDING`, `AUTHORIZED`, `DECLINED`, `CAPTURED`, `REFUNDED` | `DECLINED`, `REFUNDED` |
| a shipment (`Shipment.status`) | `CREATED`, `DISPATCHED`, `DELIVERED`, `CANCELLED` | `DELIVERED`, `CANCELLED` |
| an invoice (`Invoice.status`) | `PENDING`, `ISSUED`, `VOIDED`, `CREDITED`, `FAILED` | `VOIDED`, `CREDITED`, `FAILED` |

A reply about an order, payment, shipment or invoice the instance does not know has the status `UNKNOWN`.

**Failure names.** Where a saga writes "the failure's name" (a `reason`, or the `<REASON>` of a `detail`), it is the
`reason` of the library's local `SagaCommandFailed` notice for the command: `NO_HANDLER`, `DENIED`, `INVALID`,
`FAILED` (the handler failed: an out-of-stock reservation, a refused capture), `UNKNOWN_OUTCOME` (the partner call's
outcome is unknown: a `crash-` job) or `EXHAUSTED` (the library-author page *Writing a library*, sagas).

## Outcomes by prefix

A lower-case prefix of a field decides the outcome; it is matched at the start of the value, case-sensitive.

| Field | Prefix | Outcome |
|---|---|---|
| `sku` | `out-` | no stock: `stock.ReserveStock` fails |
| `sku` | `webhook-`, `topic-`, `poll-`, `silent-`, `crash-` | how the supplier answers a restock of that SKU |
| `customer` | `declined-` | the gateway answers, the payment is declined (`reason` `DECLINED`) |
| `customer` | `nocapture-` | the payment is authorized; `payments.CapturePayment` fails |
| `customer` | `noinvoice-` | billing records the invoice `PENDING` and never issues it: the shipment waits `INVOICE_DEADLINE` and is cancelled `NOT_INVOICED` |
| `customer` | `webhook-`, `topic-`, `poll-`, `silent-`, `crash-` | how the gateway, the carrier and the invoicing authority answer |

The supplier's job is named by the SKU, the gateway's, the carrier's and the invoicing authority's by the customer, so
the partner prefixes act as [partner.md](partner.md) says: `webhook-`, `topic-` and a name with no partner prefix are
answered after the print delay (1 s), `poll-` after the poll delay (5 s, the slow partner), `silent-` never (the timeout
path), and `crash-` stops the partner during the submit (the unknown-outcome path). `declined-`, `nocapture-` and
`noinvoice-` are no partner prefixes: the partner answers such a job after 1 s (billing never submits a `noinvoice-`
invoice).

What an order placed on `example-a` becomes, by its customer, for an SKU with no prefix (it follows from the sections
below):

| Customer | The order ends | `reason` | `detail` |
|---|---|---|---|
| no prefix, `webhook-`, `topic-`, `poll-` | `COMPLETED` | `""` | `""` |
| `declined-` | `CANCELLED` | `PAYMENT_DECLINED` | `DECLINED` |
| `nocapture-` | `CANCELLED` | `STEP_FAILED` | `payments.CapturePayment: FAILED` |
| `silent-` | `CANCELLED`, after `PAYMENT_DEADLINE` | `PAYMENT_TIMEOUT` | `""` |
| `crash-` | `CANCELLED` | `PAYMENT_DECLINED` | `UNKNOWN_OUTCOME` |
| `noinvoice-` | `CANCELLED`, after `INVOICE_DEADLINE` | `SHIPMENT_CANCELLED` | `NOT_INVOICED` |

and an order of an `out-` SKU ends `CANCELLED` with `OUT_OF_STOCK` and `stock.ReserveStock: FAILED`.

A `noinvoice-` order is paid and dispatched, then: its invoice stays `PENDING` (no `billing.InvoiceRequested`, no
`billing.InvoiceIssued`); the shipment's `invoice-timeout` cancels the shipment with `reason` `NOT_INVOICED`;
`orders.Fulfilment` cancels the order (`SHIPMENT_CANCELLED`, detail `NOT_INVOICED`) and compensates; billing's handler
of `orders.OrderCancelled` voids the invoice. It ends with the order `CANCELLED`, the payment `REFUNDED`, the stock
released, the shipment `CANCELLED` (`NOT_INVOICED`) and the invoice `VOIDED` (`ORDER_CANCELLED`).

## Orders (example-a)

`Order{orderId, customer, sku, quantity, amount, status, reason, detail, dispatched, refunded, stockReleased,
shipmentCancelled, invoiced, invoiceStatus, invoiceNumber, creditNoteId}` is an order as `example-a` keeps it: `amount`
is `quantity × UNIT_PRICE`; `reason` and `detail` are those of its cancellation (`""` otherwise); the five flags and
the three invoice strings are set by `example-a`'s event handlers ([Plain event handlers](#plain-event-handlers)):
`invoiceStatus` is `""`, `ISSUED`, `VOIDED` or `CREDITED`, `invoiceNumber` the issued invoice's `number`,
`creditNoteId` its credit note's id (`GET /orders/{orderId}` may fill all three with another status of the invoice,
`PENDING` or `FAILED` included). `GET /orders/{orderId}` also asks `billing.GetInvoice{invoiceId: inv-<orderId>}`
and, when its status is not `UNKNOWN`, answers the invoice's `status`, `number` and `creditNoteId` in those three
fields (on a failure of that query it keeps the recorded values). An order the instance does not know is written with
the asked `orderId`, `status` `UNKNOWN`, every other string `""`, the numbers 0 and the flags `false`.

### orders.PlaceOrder

Command owned by `example-a`: records the order `orderId` with `status` `PLACED`, `amount` `quantity × UNIT_PRICE`,
`reason` and `detail` `""` and the flags `false`; publishes `orders.OrderPlaced`; replies `OrderStatus{orderId, status}`
with `PLACED`. An `orderId` already known: replies its current status, changes nothing and publishes nothing. Every
`orders.OrderPlaced` starts `orders.Fulfilment`.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2}
```

```json reply
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "PLACED"}
```

### orders.CancelOrder

Command owned by `example-a`: `reason` is one of the reasons of `orders.OrderCancelled`, `detail` a text (`""` when
there is none). An order `PLACED` or `CONFIRMED` becomes `CANCELLED` with that `reason` and `detail`, and
`orders.OrderCancelled` is published. An order `CANCELLED` or `COMPLETED` is unchanged (it keeps its first `reason` and
`detail`) and nothing is published. Reply `OrderStatus{orderId, status}`: the status after the command, `UNKNOWN` for
an order the instance does not know (nothing is recorded).

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "reason": "REQUESTED", "detail": ""}
```

```json reply
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CANCELLED"}
```

### orders.ConfirmOrder

Command owned by `example-a`: an order `PLACED` becomes `CONFIRMED` and `orders.OrderConfirmed` is published; any other
order is unchanged and nothing is published. Reply `OrderStatus{orderId, status}`: the status after the command,
`UNKNOWN` for an order the instance does not know.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CONFIRMED"}
```

### orders.CompleteOrder

Command owned by `example-a`: an order `CONFIRMED` becomes `COMPLETED` and `orders.OrderCompleted` is published; any
other order is unchanged and nothing is published. Reply `OrderStatus{orderId, status}`: the status after the command,
`UNKNOWN` for an order the instance does not know.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "COMPLETED"}
```

### orders.GetOrder

Query owned by `example-a`: replies the `Order` of `orderId` (status `UNKNOWN` when the instance does not know it).

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2,
 "amount": 20, "status": "COMPLETED", "reason": "", "detail": "", "dispatched": true, "refunded": false,
 "stockReleased": false, "shipmentCancelled": false,
 "invoiced": true, "invoiceStatus": "ISSUED", "invoiceNumber": "INV-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "creditNoteId": ""}
```

### orders.ListOrders

Streaming query owned by `example-a`: streams, as items `Order`, the orders this instance knows whose `orderId` starts
with `prefix` (`""`: all of them), in the order they were placed. No order matches: an empty stream.

```json payload
{"prefix": "ord-"}
```

```json item
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2,
 "amount": 20, "status": "PLACED", "reason": "", "detail": "", "dispatched": false, "refunded": false,
 "stockReleased": false, "shipmentCancelled": false,
 "invoiced": false, "invoiceStatus": "", "invoiceNumber": "", "creditNoteId": ""}
```

### orders.WatchOrder

Subscription query owned by `example-a` on the order `orderId`: the initial result is its `Order` (status `UNKNOWN`
when the instance does not know it), and an update `Order` is emitted each time its status changes on the instance
(`UNKNOWN` to `PLACED` included); a change of a flag alone emits nothing.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json initial
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2,
 "amount": 20, "status": "PLACED", "reason": "", "detail": "", "dispatched": false, "refunded": false,
 "stockReleased": false, "shipmentCancelled": false,
 "invoiced": false, "invoiceStatus": "", "invoiceNumber": "", "creditNoteId": ""}
```

```json update
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2,
 "amount": 20, "status": "CONFIRMED", "reason": "", "detail": "", "dispatched": false, "refunded": false,
 "stockReleased": false, "shipmentCancelled": false,
 "invoiced": false, "invoiceStatus": "", "invoiceNumber": "", "creditNoteId": ""}
```

### orders.OrderPlaced

Event published by `example-a` while handling `orders.PlaceOrder`, keyed by `orderId`. It starts `orders.Fulfilment`.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2,
 "amount": 20, "at": "2026-11-30T12:00:00.123Z"}
```

### orders.OrderConfirmed

Event published by `example-a` while handling `orders.ConfirmOrder`, keyed by `orderId`.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "at": "2026-11-30T12:00:02.123Z"}
```

### orders.OrderCancelled

Event published by `example-a` while handling `orders.CancelOrder`, keyed by `orderId`. `reason`:

| `reason` | Sent by | `detail` |
|---|---|---|
| `OUT_OF_STOCK` | `orders.Fulfilment`: `stock.ReserveStock` failed with `FAILED` | `stock.ReserveStock: FAILED` |
| `PAYMENT_DECLINED` | `orders.Fulfilment`: `payments.PaymentDeclined` | the event's `reason` |
| `PAYMENT_TIMEOUT` | `orders.Fulfilment`: no `payments.PaymentAuthorized` within `PAYMENT_DEADLINE` | `""` |
| `SHIPMENT_CANCELLED` | `orders.Fulfilment`: `shipping.ShipmentCancelled` | the event's `reason` |
| `STEP_FAILED` | `orders.Fulfilment`: any other failed command | `<commandType>: <REASON>` |
| `REQUESTED` | `POST /orders/{orderId}/cancel` | `""` |

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "reason": "PAYMENT_DECLINED", "detail": "DECLINED",
 "at": "2026-11-30T12:00:02.123Z"}
```

### orders.OrderCompleted

Event published by `example-a` while handling `orders.CompleteOrder`, keyed by `orderId`.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "at": "2026-11-30T12:00:06.123Z"}
```

## Stock (example-b)

`example-b` keeps, per SKU, a `level` (the units free to reserve), `reserved` (the units held by reservations that are
`RESERVED`), `restockStatus` and `restockReason` (`""` unless `restockStatus` is `FAILED`), and the `restockId` of its
current restock (`""` until the first `stock.StockLow`; internal state, in no reply); and per `orderId` one
reservation (its `sku`, `quantity`, status and the reply first given). An SKU the instance has not touched starts at
`INITIAL_STOCK`, `reserved` 0, `restockStatus` `NONE`, `restockReason` `""`. An SKU is touched when a
`stock.ReserveStock` (whether it succeeds or not) or a `stock.Restock` names it; `stock.GetStockLevel` alone does not
touch it. `StockLevel{sku, level, reserved, restockStatus, restockReason}` is an SKU as `example-b` keeps it, without
its `restockId`.

A reservation moves `quantity` from `level` to `reserved`; a release moves it back; a commit (`orders.OrderCompleted`)
takes it out of `reserved`, `level` unchanged; a restock adds to `level`.

### stock.ReserveStock

Command owned by `example-b`. When `quantity` is above the SKU's `level`, the handler fails (out of stock): no
reservation is recorded, the level does not change and nothing is published (the SKU is still touched). Otherwise the
reservation of `orderId` is recorded as `RESERVED`, `level` drops and `reserved` grows by `quantity`,
`stock.StockReserved` is published, and then, when the new `level` is `LOW_LEVEL` or less and `restockStatus` is not
`ORDERED`, a new `restockId` is made and kept as the SKU's current one, `restockStatus` becomes `ORDERED`
(`restockReason` `""`), and `stock.StockLow` is published with that `restockId`. Reply `StockReservation{orderId, sku, quantity, level}`, `level`
the new one. An `orderId` that already has a reservation (whatever its status): the reply it was first given, nothing
changed, nothing published.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "sku": "mug-blue", "quantity": 2}
```

```json reply
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "sku": "mug-blue", "quantity": 2, "level": 98}
```

### stock.ReleaseStock

Command owned by `example-b`: a reservation of `orderId` that is `RESERVED` becomes `RELEASED`, its `quantity` goes
back from `reserved` to `level`, `stock.StockReleased` is published, and the reply has `released` `true`. Otherwise (no
reservation, or one `RELEASED` or `COMMITTED`) `released` is `false` and nothing is published. It never fails. Reply
`StockRelease{orderId, released}`.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "released": true}
```

### stock.Restock

Command owned by `example-b` (sent by the restock saga with `RESTOCK_QUANTITY`, or over HTTP): adds `quantity` to the
SKU's `level`; when `restockStatus` was `ORDERED` it becomes `DELIVERED` (`restockReason` `""`); publishes
`stock.StockRestocked`. Reply the SKU's `StockLevel` after the command. It has no id, on purpose: every
`stock.Restock` adds, so a `stock.Restock` delivered twice adds twice and publishes twice. It is the one command of the
story whose repeat changes state, and so the one saga command of the story that is not idempotent by the library's
`idempotency-key` header, on purpose: a relay that sends it again after an answer it did not get adds again.

```json payload
{"sku": "mug-blue", "quantity": 100}
```

```json reply
{"sku": "mug-blue", "level": 118, "reserved": 82, "restockStatus": "DELIVERED", "restockReason": ""}
```

### stock.GetStockLevel

Query owned by `example-b`: replies the `StockLevel` of `sku`; an SKU the instance never touched answers its initial
level (`INITIAL_STOCK`, `reserved` 0, `NONE`, `""`).

```json payload
{"sku": "mug-blue"}
```

```json reply
{"sku": "mug-blue", "level": 98, "reserved": 2, "restockStatus": "NONE", "restockReason": ""}
```

### stock.ListStock

Streaming query owned by `example-b`: streams, as items `StockLevel`, the SKUs this instance has touched whose `sku`
starts with `prefix` (`""`: all of them), in the order they were first touched.

```json payload
{"prefix": "mug-"}
```

```json item
{"sku": "mug-blue", "level": 98, "reserved": 2, "restockStatus": "NONE", "restockReason": ""}
```

### stock.WatchStockLevel

Subscription query owned by `example-b` on `sku`: the initial result is its `StockLevel` (its initial level when never
touched), and an update `StockLevel` is emitted each time its `level` or its `restockStatus` changes on the instance (the first touch of an SKU
included: a restock of 5 of a never-touched SKU emits `level` 105 after an initial 100).

```json payload
{"sku": "mug-blue"}
```

```json initial
{"sku": "mug-blue", "level": 100, "reserved": 0, "restockStatus": "NONE", "restockReason": ""}
```

```json update
{"sku": "mug-blue", "level": 98, "reserved": 2, "restockStatus": "NONE", "restockReason": ""}
```

### stock.StockReserved

Event published by `example-b` while handling `stock.ReserveStock`, keyed by `orderId`; `level` is the SKU's level
after the reservation.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "sku": "mug-blue", "quantity": 2, "level": 98,
 "at": "2026-11-30T12:00:00.456Z"}
```

### stock.StockReleased

Event published by `example-b` when a reservation is released (`stock.ReleaseStock`, or its handler of
`orders.OrderCancelled`), keyed by `orderId`; `level` is the SKU's level after the release.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "sku": "mug-blue", "quantity": 2, "level": 100,
 "at": "2026-11-30T12:00:03.456Z"}
```

### stock.StockRestocked

Event published by `example-b` while handling `stock.Restock`, keyed by `sku`; `quantity` is what was added, `level`
the SKU's level after it.

```json payload
{"sku": "mug-blue", "quantity": 100, "level": 118, "at": "2026-11-30T12:00:05.456Z"}
```

### stock.StockLow

Event published by `example-b` while handling a `stock.ReserveStock` that left the level at `LOW_LEVEL` or less while
no restock of the SKU was `ORDERED`, keyed by `sku`; `level` is the level after the reservation, `restockId` a new
UUID, kept as the SKU's current `restockId`. Every `stock.StockLow` starts a new instance of `stock.Restocking`.

```json payload
{"sku": "mug-blue", "level": 18, "restockId": "2d7e4f1a-9c3b-4a8e-b6d5-0f1e2a3b4c5d", "at": "2026-11-30T12:00:00.456Z"}
```

### stock.OrderFromSupplier

Command owned by `example-b`, sent by `stock.Restocking`: submits the partner job `{jobId, name: sku}` with an
idempotency key and the service's reply webhook and reply topic, as `examples.PrintBanner` does ([partner.md, The
saga's side](partner.md#the-sagas-side)). No reply content.

```json payload
{"jobId": "restock-2d7e4f1a-9c3b-4a8e-b6d5-0f1e2a3b4c5d", "sku": "poll-mug"}
```

```json reply
{}
```

### stock.PollSupplier

Command owned by `example-b`: asks the partner about job `jobId`, poll number `attempt` (from 1), as
`examples.PollBannerJob` does; the handler publishes `stock.SupplierDelivered` (`sku` the job's `name`) when the job is
done. No reply content.

```json payload
{"jobId": "restock-2d7e4f1a-9c3b-4a8e-b6d5-0f1e2a3b4c5d", "attempt": 1}
```

```json reply
{}
```

### stock.SupplierDelivered

Event of `example-b`, keyed by `sku`: the supplier delivered the restock of `jobId` (reported by webhook, by the
partner topic, or found by polling). It is published to the event store only when the poll handler finds the job done.
A notification on the webhook or on the reply topic becomes this event inside the service (the library hands it to
the service's own handlers and saga) and is not published.

```json payload
{"jobId": "restock-2d7e4f1a-9c3b-4a8e-b6d5-0f1e2a3b4c5d", "sku": "poll-mug"}
```

### stock.RestockFailed

Event of `example-b`, published by `stock.Restocking` keyed by `sku`: the restock of `jobId` was not delivered;
`reason` is `TIMEOUT` or the failure's name.

```json payload
{"jobId": "restock-2d7e4f1a-9c3b-4a8e-b6d5-0f1e2a3b4c5d", "sku": "silent-mug", "reason": "TIMEOUT"}
```

## Payments (example-c)

`Payment{paymentId, orderId, customer, amount, status, reason, orderCancelled, settled}` is a payment as `example-c`
keeps it: `reason` is that of its `payments.PaymentDeclined` (`""` otherwise); the flags are set by `example-c`'s event
handlers ([Plain event handlers](#plain-event-handlers)). A payment the instance does not know is written with the
asked `paymentId`, `status` `UNKNOWN`, every other string `""`, `amount` 0 and the flags `false`. "The payment of an
order" is every payment the instance recorded with that `orderId`.

### payments.AuthorizePayment

Command owned by `example-c`: records the payment `paymentId` with `status` `PENDING`, `reason` `""` and the flags
`false`; publishes `payments.PaymentRequested`, which starts `payments.Payment`; replies `PaymentStatus{paymentId,
status}` with `PENDING`. A `paymentId` already known: replies its current status, changes nothing and publishes
nothing.

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "amount": 20}
```

```json reply
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "PENDING"}
```

### payments.CapturePayment

Command owned by `example-c`: a payment `AUTHORIZED` becomes `CAPTURED` and `payments.PaymentCaptured` is published; a
payment `CAPTURED` is unchanged and nothing is published. The handler fails (nothing changes, nothing is published)
for a payment of any other status, for an unknown `paymentId`, and for a payment whose `customer` starts with
`nocapture-`. Reply `PaymentStatus{paymentId, status}`.

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CAPTURED"}
```

### payments.RefundPayment

Command owned by `example-c`: a payment `PENDING`, `AUTHORIZED` or `CAPTURED` becomes `REFUNDED` and
`payments.PaymentRefunded` is published; a payment `REFUNDED` or `DECLINED` is unchanged and nothing is published.
It never fails. Reply `PaymentStatus{paymentId, status}`: the status after the command, `UNKNOWN` for a payment the
instance does not know (nothing is recorded).

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "REFUNDED"}
```

### payments.GetPayment

Query owned by `example-c`: replies the `Payment` of `paymentId` (status `UNKNOWN` when the instance does not know it).

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "amount": 20, "status": "CAPTURED", "reason": "", "orderCancelled": false,
 "settled": false}
```

### payments.ListPayments

Streaming query owned by `example-c`: streams, as items `Payment`, the payments this instance knows whose `paymentId`
starts with `prefix` (`""`: all of them), in the order they were recorded.

```json payload
{"prefix": "pay-"}
```

```json item
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "amount": 20, "status": "PENDING", "reason": "", "orderCancelled": false,
 "settled": false}
```

### payments.WatchPayment

Subscription query owned by `example-c` on the payment `paymentId`: the initial result is its `Payment` (status
`UNKNOWN` when the instance does not know it), and an update `Payment` is emitted each time its status changes on the
instance (`UNKNOWN` to `PENDING` included); a change of a flag alone emits nothing.

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json initial
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "amount": 20, "status": "PENDING", "reason": "", "orderCancelled": false,
 "settled": false}
```

```json update
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "amount": 20, "status": "AUTHORIZED", "reason": "", "orderCancelled": false,
 "settled": false}
```

### payments.PaymentAuthorized

Event published by `payments.Payment` when the gateway authorized the payment, keyed by `orderId`.

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "amount": 20, "at": "2026-11-30T12:00:01.789Z"}
```

### payments.PaymentDeclined

Event published by `payments.Payment` when the payment is not authorized, keyed by `orderId`. `reason`: `DECLINED`
(the gateway declined it: a `declined-` customer), `TIMEOUT` (no answer within `PARTNER_TIMEOUT`), or the failure's name
of a command the saga sent (`UNKNOWN_OUTCOME`, …).

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "reason": "DECLINED", "at": "2026-11-30T12:00:01.789Z"}
```

### payments.PaymentCaptured

Event published by `example-c` while handling `payments.CapturePayment`, keyed by `orderId`.

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "amount": 20, "at": "2026-11-30T12:00:02.789Z"}
```

### payments.PaymentRefunded

Event published by `example-c` while handling `payments.RefundPayment`, keyed by `orderId`.

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "amount": 20, "at": "2026-11-30T12:00:03.789Z"}
```

### payments.PaymentRequested

Event of `example-c`, published while handling `payments.AuthorizePayment`, keyed by `orderId`. It starts
`payments.Payment` (a saga starts on an event; `payments.AuthorizePayment` is a command).

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "amount": 20, "at": "2026-11-30T12:00:00.789Z"}
```

### payments.SubmitToGateway

Command owned by `example-c`, sent by `payments.Payment` with `jobId` the `paymentId`: submits the partner job
`{jobId, name: customer}` with an idempotency key, as `examples.PrintBanner` does, and with the service's reply
webhook and reply topic (the gateway is polled only for a `poll-` customer). No reply content.

```json payload
{"jobId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada"}
```

```json reply
{}
```

### payments.PollGateway

Command owned by `example-c`: asks the partner about job `jobId`, poll number `attempt` (from 1), as
`examples.PollBannerJob` does; the handler publishes `payments.GatewayAnswered` (`paymentId` the `jobId`, `customer`
the job's `name`) when the job is done. No reply content.

```json payload
{"jobId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "attempt": 1}
```

```json reply
{}
```

### payments.GatewayAnswered

Event of `example-c`, keyed by `paymentId`: the gateway answered the payment's job (reported by webhook, by the
partner topic, or found by polling). It is published to the event store only when the poll handler finds the job done;
a notification on the webhook or the reply topic becomes it inside the service and is not published. The saga decides
from `customer` whether it was authorized or declined.

```json payload
{"paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada"}
```

## Shipping (example-d)

`Shipment{shipmentId, orderId, customer, sku, quantity, status, reason, paid, orderCancelled}` is a shipment as
`example-d` keeps it: `reason` is that of its cancellation (`""` otherwise); the flags are set by `example-d`'s event
handlers ([Plain event handlers](#plain-event-handlers)). A shipment the instance does not know is written with the
asked `shipmentId`, `status` `UNKNOWN`, every other string `""`, `quantity` 0 and the flags `false`. "The shipment of
an order" is every shipment the instance recorded with that `orderId`.

### shipping.CreateShipment

Command owned by `example-d`: records the shipment `shipmentId` with `status` `CREATED`, `reason` `""` and the flags
`false`; publishes `shipping.ShipmentCreated`; replies `ShipmentStatus{shipmentId, status}` with `CREATED`. A
`shipmentId` already known: replies its current status, changes nothing and publishes nothing.

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2}
```

```json reply
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CREATED"}
```

### shipping.CancelShipment

Command owned by `example-d`: a shipment `CREATED` or `DISPATCHED` becomes `CANCELLED` with `reason` `REQUESTED` and
`shipping.ShipmentCancelled` is published; a shipment `DELIVERED` or `CANCELLED` is unchanged and nothing is published.
It never fails. Reply `ShipmentStatus{shipmentId, status}`: the status after the command, `UNKNOWN` for a shipment the
instance does not know (nothing is recorded).

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CANCELLED"}
```

### shipping.MarkDelivered

Command owned by `example-d` (sent by `shipping.Shipment`, or over HTTP): a shipment `DISPATCHED` becomes `DELIVERED`
and `shipping.ShipmentDelivered` is published; any other shipment is unchanged and nothing is published. Reply
`ShipmentStatus{shipmentId, status}`: the status after the command, `UNKNOWN` for a shipment the instance does not
know.

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "DELIVERED"}
```

### shipping.GetShipment

Query owned by `example-d`: replies the `Shipment` of `shipmentId` (status `UNKNOWN` when the instance does not know
it).

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2, "status": "DELIVERED", "reason": "", "paid": true,
 "orderCancelled": false}
```

### shipping.ListShipments

Streaming query owned by `example-d`: streams, as items `Shipment`, the shipments this instance knows whose
`shipmentId` starts with `prefix` (`""`: all of them), in the order they were recorded.

```json payload
{"prefix": "ship-"}
```

```json item
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2, "status": "CREATED", "reason": "", "paid": false,
 "orderCancelled": false}
```

### shipping.WatchShipment

Subscription query owned by `example-d` on the shipment `shipmentId`: the initial result is its `Shipment` (status
`UNKNOWN` when the instance does not know it), and an update `Shipment` is emitted each time its status changes on the
instance (`UNKNOWN` to `CREATED` included); a change of a flag alone emits nothing.

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json initial
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2, "status": "CREATED", "reason": "", "paid": false,
 "orderCancelled": false}
```

```json update
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "sku": "mug-blue", "quantity": 2, "status": "DISPATCHED", "reason": "", "paid": true,
 "orderCancelled": false}
```

### shipping.ShipmentCreated

Event published by `example-d` while handling `shipping.CreateShipment`, keyed by `orderId`. It starts
`shipping.Shipment`.

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "at": "2026-11-30T12:00:02.012Z"}
```

### shipping.ShipmentDispatched

Event published by `shipping.Shipment` when the carrier's label is ready, keyed by `orderId`.

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "at": "2026-11-30T12:00:03.012Z"}
```

### shipping.ShipmentDelivered

Event published by `example-d` while handling `shipping.MarkDelivered`, keyed by `orderId`.

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "at": "2026-11-30T12:00:06.012Z"}
```

### shipping.ShipmentCancelled

Event published by `example-d`, keyed by `orderId`: by `shipping.CancelShipment` (`reason` `REQUESTED`), or by
`shipping.Shipment` (`reason` `TIMEOUT`, no label within `PARTNER_TIMEOUT`; `NOT_INVOICED`, no `billing.InvoiceIssued`
within `INVOICE_DEADLINE` of the dispatch; or the failure's name of a command the saga sent).

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "reason": "REQUESTED", "at": "2026-11-30T12:00:03.012Z"}
```

### shipping.RequestLabel

Command owned by `example-d`, sent by `shipping.Shipment` with `jobId` the `shipmentId`: submits the partner job
`{jobId, name: customer}` with an idempotency key, as `examples.PrintBanner` does, and with the service's reply
webhook and reply topic (the carrier is polled only for a `poll-` customer). No reply content.

```json payload
{"jobId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada"}
```

```json reply
{}
```

### shipping.PollCarrier

Command owned by `example-d`: asks the partner about job `jobId`, poll number `attempt` (from 1), as
`examples.PollBannerJob` does; the handler publishes `shipping.LabelReady` (`shipmentId` the `jobId`, `customer` the
job's `name`) when the job is done. No reply content.

```json payload
{"jobId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "attempt": 1}
```

```json reply
{}
```

### shipping.LabelReady

Event of `example-d`, keyed by `shipmentId`: the carrier's label of the shipment is ready (reported by webhook, by the
partner topic, or found by polling). It is published to the event store only when the poll handler finds the job done;
a notification on the webhook or the reply topic becomes it inside the service and is not published.

```json payload
{"shipmentId": "ship-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada"}
```

## Billing (example-e)

`Invoice{invoiceId, orderId, paymentId, customer, sku, amount, status, number, reason, creditNoteId, at}` is an invoice
as `example-e` keeps it: `amount` an integer, `at` the time of its last status change, every other field a string;
`number` (`INV-<orderId>` once issued), `reason` (of its voiding, crediting or failure) and `creditNoteId`
(`cn-<orderId>` once credited) are `""` until set. Its `status` is `PENDING`, `ISSUED`, `VOIDED`, `CREDITED` or `FAILED`.
An invoice the instance does not know is written with the asked `invoiceId`, `status` `UNKNOWN`, every other string
`""`, `amount` 0 and `at` `""`. "The invoice of an order" is `inv-<orderId>`, or the last invoice the instance
recorded with that `orderId`. Every billing event is keyed by `orderId`, except `billing.InvoiceReady`, keyed by
`invoiceId`.

### billing.IssueInvoice

Command owned by `example-e` (sent by its handler of `payments.PaymentCaptured`, or over HTTP). `invoiceId`, `orderId`
and `paymentId` must not be blank. An `invoiceId` already known: replies its current status, changes nothing and
publishes nothing. Otherwise the handler first sends `orders.GetOrder{orderId}` and `payments.GetPayment{paymentId}`
through the hub: a known order gives `customer` and `sku`, a known payment `amount`; for an owner that answers `UNKNOWN`
the command's own `customer` and `sku` (not blank) and `amount` (at least 1) are used, and a missing one makes the
command invalid. It records the invoice `PENDING` with those fields (`number`, `reason`, `creditNoteId` `""`, `at`
now), then publishes `billing.InvoiceRequested`, which starts `billing.Invoicing`, unless the customer starts with
`noinvoice-` (then nothing is published: billing never issues it). Reply `InvoiceStatus{invoiceId, status}` with
`PENDING`.

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "", "sku": "", "amount": 20}
```

```json reply
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "PENDING"}
```

### billing.VoidInvoice

Command owned by `example-e`: an invoice `PENDING` or `ISSUED` becomes `VOIDED` with `reason`, `at` now, and
`billing.InvoiceVoided` is published; an invoice `VOIDED`, `CREDITED` or `FAILED` is unchanged and nothing is
published. Reply `InvoiceStatus{invoiceId, status}`: the status after the command, `UNKNOWN` for an invoice the instance
does not know.

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "reason": "ORDER_CANCELLED"}
```

```json reply
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "VOIDED"}
```

### billing.CreditInvoice

Command owned by `example-e`: an invoice `ISSUED` becomes `CREDITED` with `creditNoteId` `cn-<orderId>`, `reason`,
`at` now, and `billing.CreditNoteIssued` is published; an invoice of any other status is unchanged and nothing is
published. Reply `InvoiceStatus{invoiceId, status}`: the status after the command, `UNKNOWN` for an invoice the instance
does not know.

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "reason": "PAYMENT_REFUNDED"}
```

```json reply
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "status": "CREDITED"}
```

### billing.GetInvoice

Query owned by `example-e`: replies the `Invoice` of `invoiceId` (status `UNKNOWN` when the instance does not know it).
`example-a` sends it for `GET /orders/{orderId}`.

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
 "amount": 20, "status": "ISSUED", "number": "INV-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "reason": "",
 "creditNoteId": "", "at": "2026-11-30T12:00:04.345Z"}
```

### billing.ListInvoices

Streaming query owned by `example-e`: streams, as items `Invoice`, the invoices this instance knows whose `invoiceId`
starts with `prefix` (`""`: all of them), in the order they were recorded.

```json payload
{"prefix": "inv-"}
```

```json item
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
 "amount": 20, "status": "PENDING", "number": "", "reason": "", "creditNoteId": "", "at": "2026-11-30T12:00:03.345Z"}
```

### billing.WatchInvoice

Subscription query owned by `example-e` on the invoice `invoiceId`: the initial result is its `Invoice` (status
`UNKNOWN` when the instance does not know it), and an update `Invoice` is emitted each time its status changes on the
instance (`UNKNOWN` to `PENDING` included).

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json initial
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
 "amount": 20, "status": "PENDING", "number": "", "reason": "", "creditNoteId": "", "at": "2026-11-30T12:00:03.345Z"}
```

```json update
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "paymentId": "pay-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada", "sku": "mug-blue",
 "amount": 20, "status": "ISSUED", "number": "INV-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "reason": "",
 "creditNoteId": "", "at": "2026-11-30T12:00:04.345Z"}
```

### billing.InvoiceIssued

Event published by `billing.Invoicing` when the invoicing authority answered, keyed by `orderId`; `number` is
`INV-<orderId>`.

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "sku": "mug-blue", "amount": 20, "number": "INV-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "at": "2026-11-30T12:00:04.345Z"}
```

### billing.InvoiceVoided

Event published by `example-e` while handling `billing.VoidInvoice` (its handlers of `orders.OrderCancelled` and
`payments.PaymentRefunded`, or `POST /invoices/{invoiceId}/void`), keyed by `orderId`. `reason`: `ORDER_CANCELLED`,
`PAYMENT_REFUNDED` or `REQUESTED`.

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "reason": "ORDER_CANCELLED", "at": "2026-11-30T12:00:20.345Z"}
```

### billing.CreditNoteIssued

Event published by `example-e` while handling `billing.CreditInvoice`, keyed by `orderId`; `creditNoteId` is
`cn-<orderId>`, `amount` the invoice's. `reason`: `PAYMENT_REFUNDED` or `REQUESTED`.

```json payload
{"creditNoteId": "cn-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "amount": 20, "reason": "PAYMENT_REFUNDED", "at": "2026-11-30T12:00:08.345Z"}
```

### billing.InvoiceRequested

Event of `example-e`, published while handling `billing.IssueInvoice` (never for a `noinvoice-` customer), keyed by
`orderId`. It starts `billing.Invoicing`.

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "customer": "webhook-ada", "sku": "mug-blue", "amount": 20, "at": "2026-11-30T12:00:03.345Z"}
```

### billing.InvoiceReady

Event of `example-e`, keyed by `invoiceId`: the invoicing authority answered the invoice's job (reported by webhook, by
the partner topic, or found by polling). It is published to the event store only when the poll handler finds the job
done; a notification on the webhook or the reply topic becomes it inside the service and is not published.

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada"}
```

### billing.InvoiceFailed

Event of `example-e`, published by `billing.Invoicing` keyed by `orderId`: the invoice was not issued; `reason` is
`TIMEOUT` or the failure's name.

```json payload
{"invoiceId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "reason": "TIMEOUT", "at": "2026-11-30T12:00:33.345Z"}
```

### billing.SubmitInvoice

Command owned by `example-e`, sent by `billing.Invoicing` with `jobId` the `invoiceId`: submits the partner job
`{jobId, name: customer}` with an idempotency key, as `examples.PrintBanner` does, and with the service's reply webhook
and reply topic (the authority is polled only for a `poll-` customer). No reply content.

```json payload
{"jobId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "customer": "webhook-ada"}
```

```json reply
{}
```

### billing.PollInvoice

Command owned by `example-e`: asks the partner about job `jobId`, poll number `attempt` (from 1), as
`examples.PollBannerJob` does; the handler publishes `billing.InvoiceReady` (`invoiceId` the `jobId`, `customer` the
job's `name`) when the job is done. No reply content.

```json payload
{"jobId": "inv-ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17", "attempt": 1}
```

```json reply
{}
```

## The order facts

### examples.OrderFacts

Shared query: what the answering instance knows of the order `orderId`. Reply `OrderFactsAnswer{service, instance,
orderId, status, facts}`:

- `status` is the answering service's own view of the order: on `example-a` the order's status; on `example-b` the
  status of the order's reservation (`RESERVED`, `RELEASED`, `COMMITTED`); on `example-c` the status of the payment of
  the order; on `example-d` the status of the shipment of the order; on `example-e` the status of the invoice of the
  order; `UNKNOWN` when the instance knows nothing of it. When the instance recorded several payments, shipments or
  invoices with that `orderId`, it is the status of the last one recorded.
- `facts` is the list of `Fact{type, at}` of the story events this instance published with that `orderId`: the
  events of the Types table with `all five` in "Declared by" whose `orderId` is the order (so never `stock.StockLow`
  nor `stock.StockRestocked`, and never a private type), oldest first: `type` the wire name, `at` the event's `at`.
  `[]` when there are none.

```json payload
{"orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17"}
```

```json reply
{"service": "example-c", "instance": "9d8e7f6a5b4c", "orderId": "ord-5b0c2a1e-7d3f-4c9a-8e21-3f6b9a0d4c17",
 "status": "CAPTURED",
 "facts": [{"type": "payments.PaymentAuthorized", "at": "2026-11-30T12:00:01.789Z"},
           {"type": "payments.PaymentCaptured", "at": "2026-11-30T12:00:02.789Z"}]}
```

## The story's sagas

Each service runs one saga of the story. "Send" is a saga command, with the library's idempotency key, through a hub to
its owner when the owner is another service. In the sandbox a command to the saga's own service goes through a hub too,
as every command does there (with the library's default it is answered inside the service by its own handler), so the
relay's rules below, its retries while no hub or no owner answers included, apply to it as to the others; a command that
fails for good comes back to the saga as the library's local `SagaCommandFailed` notice, whose `reason` is the failure's
name ([The story: values](#the-story-values)). "End" ends the saga: what arrives for it later is ignored.

**orders.Fulfilment** (`example-a`), started by `orders.OrderPlaced`, associated by `orderId`. Its state is the
order's fields and five flags: *payment requested*, *shipment requested*, *captured*, *delivered*, *cancelling*. Every
command it sends carries `orderId` as routing key.

| On | It does |
|---|---|
| `orders.OrderPlaced` | sends `stock.ReserveStock{orderId, sku, quantity}`; schedules the deadline `payment-deadline` in `PAYMENT_DEADLINE` |
| `stock.StockReserved` | sends `payments.AuthorizePayment{paymentId: pay-<orderId>, orderId, customer, amount}`; flags *payment requested* |
| `payments.PaymentAuthorized` | cancels `payment-deadline`; sends `shipping.CreateShipment{shipmentId: ship-<orderId>, orderId, customer, sku, quantity}`; flags *shipment requested* |
| `shipping.ShipmentCreated` | sends `payments.CapturePayment{paymentId: pay-<orderId>}` |
| `payments.PaymentCaptured` | flags *captured*; sends `orders.ConfirmOrder{orderId}`; when *delivered*, also sends `orders.CompleteOrder{orderId}` and ends |
| `shipping.ShipmentDelivered` | flags *delivered*; when *captured*, sends `orders.CompleteOrder{orderId}` and ends |
| `payments.PaymentDeclined` | sends `orders.CancelOrder{orderId, reason: PAYMENT_DECLINED, detail: the event's reason}` |
| the deadline `payment-deadline` | sends `orders.CancelOrder{orderId, reason: PAYMENT_TIMEOUT, detail: ""}` |
| `shipping.ShipmentCancelled` | sends `orders.CancelOrder{orderId, reason: SHIPMENT_CANCELLED, detail: the event's reason}` |
| `SagaCommandFailed` of a command that is not `orders.*` | sends `orders.CancelOrder{orderId, reason, detail}`: `reason` `OUT_OF_STOCK` when the command is `stock.ReserveStock` and the failure `FAILED`, else `STEP_FAILED`; `detail` `<commandType>: <REASON>` (`stock.ReserveStock: FAILED`) |
| `orders.OrderCancelled` | flags *cancelling*; sends, in this order, `shipping.CancelShipment{shipmentId: ship-<orderId>}` when a shipment was requested, `payments.RefundPayment{paymentId: pay-<orderId>}` when a payment was requested, `stock.ReleaseStock{orderId}` always; ends |

The captured payment and the delivered shipment may come in either order; the saga ends on the second of them only,
so a `payments.CapturePayment` that fails after the delivery still finds the saga and cancels the order. Once
*cancelling*, nothing sends `orders.CancelOrder` again. A `SagaCommandFailed` of an `orders.*` command changes
nothing.

When the owner of a step is not running, its command is not a failed command at once: the saga's relay retries it, and
it holds back the commands the saga records after it, which are sent in the order recorded once the held command went
through (the owner is back) or was given up after the attempts of the relay's settings (`EXHAUSTED`). The
`orders.CancelOrder` sent first wins. So:

- a `stock.ReserveStock` or `payments.AuthorizePayment` still held when `payment-deadline` falls due: the deadline's
  `orders.CancelOrder` is recorded while it is held and sent right after it, so the order ends `CANCELLED` with
  `PAYMENT_TIMEOUT` and `""`, whether the owner came back or the relay gave up (a held step that goes through, or is
  given up, before the deadline is as any other: the story goes on, or the order ends `STEP_FAILED` with
  `<commandType>: EXHAUSTED`). A held `payments.AuthorizePayment` whose owner comes back goes through before the
  deadline's cancel, so `example-c` records the payment and then refunds it (`payments.RefundPayment` of the
  compensation);
- a command held after `payments.PaymentAuthorized` (`shipping.CreateShipment`, `payments.CapturePayment`): when its
  owner comes back before the relay gives up, the story goes on; otherwise the order ends `CANCELLED` with
  `STEP_FAILED` and `<commandType>: EXHAUSTED`. A held `payments.CapturePayment` keeps the saga live even when the
  shipment is delivered meanwhile: the saga ends on the capture, or cancels on its failure.

**stock.Restocking** (`example-b`), started by `stock.StockLow`, associated by `jobId` = `restock-<restockId>` only:
every `stock.StockLow` starts a new instance, whatever other restock of the SKU is still live. The partner job is
`{jobId, name: sku}`; the supplier answers on the service's webhook, on its partner topic, or when polled, as the
banner saga's partner does. Every command it sends (`stock.OrderFromSupplier`, `stock.PollSupplier`, `stock.Restock`)
belongs to no order and carries `sku` as routing key.

| On | It does |
|---|---|
| `stock.StockLow` | sends `stock.OrderFromSupplier{jobId, sku}`; schedules a deadline in `PARTNER_TIMEOUT`; for a `poll-` SKU, sends `stock.PollSupplier{jobId, attempt}` every `POLL_EVERY`, `attempt` 1, 2, … |
| `stock.SupplierDelivered` | sends `stock.Restock{sku, quantity: RESTOCK_QUANTITY}`, always; ends |
| the deadline | fails the restock with `reason` `TIMEOUT` (below); ends |
| `SagaCommandFailed` | fails the restock with `reason` the failure's name (below); ends |

**Failing a restock.** Only while the SKU's current `restockId` is this saga's and its `restockStatus` is `ORDERED`:
`restockStatus` becomes `FAILED`, `restockReason` the `reason`, and `stock.RestockFailed{jobId, sku, reason}` is
published. Otherwise the saga ends and publishes nothing. So:

- a restock whose SKU was restocked by hand meanwhile (`POST /stock/{sku}/restock` turned `ORDERED` into `DELIVERED`)
  ends at its timeout with nothing published, and `restockStatus` stays `DELIVERED`;
- a restock whose SKU has a newer current restock (a later `stock.StockLow` after a hand restock) ends at its timeout
  with nothing published; the newer saga runs on its own and alone decides the SKU's `restockStatus`;
- a `stock.SupplierDelivered` always sends `stock.Restock`, which adds `RESTOCK_QUANTITY` whatever the SKU's state, and
  turns `restockStatus` into `DELIVERED` only when it is `ORDERED` (whichever restock made it `ORDERED`);
- two outcomes of one restock can race (below). `example-b` marks a restock's delivery in its memory when the saga
  handles `stock.SupplierDelivered`, before that handling commits, as long as that restock is still the SKU's current
  one (the delivery of an older restock marks nothing, so it never replaces the current restock's mark). A failure that finds the SKU already `FAILED` by
  this restock with another `reason`, a failure that finds this restock's delivery marked, and a
  `stock.SupplierDelivered` that finds the SKU `FAILED` by this restock fail their handling. So, whichever of the two
  handlers runs first, the restock ends one way only: delivered (`stock.Restock` sent, the SKU never `FAILED` by this
  restock) or failed (`FAILED` with the `reason` of the `stock.RestockFailed` published, no `stock.Restock`). A
  delivery whose handling is never written (a store failure) keeps its mark: the restock stays `ORDERED`, its
  failures fail, until the parked delivery is retried.

**payments.Payment** (`example-c`), started by `payments.PaymentRequested`, associated by `paymentId`. The partner job
is `{jobId: paymentId, name: customer}`, with the service's reply webhook and reply topic; only a `poll-` customer's
job is polled.

| On | It does |
|---|---|
| `payments.PaymentRequested` | sends `payments.SubmitToGateway{jobId: paymentId, customer}`; schedules a deadline in `PARTNER_TIMEOUT`; for a `poll-` customer, sends `payments.PollGateway{jobId, attempt}` every `POLL_EVERY`, `attempt` 1, 2, … |
| `payments.GatewayAnswered` | publishes `payments.PaymentDeclined{reason: DECLINED}` for a customer that starts with `declined-`, else `payments.PaymentAuthorized`; ends |
| the deadline | publishes `payments.PaymentDeclined{reason: TIMEOUT}`; ends |
| `SagaCommandFailed` | publishes `payments.PaymentDeclined{reason: the failure's name}`; ends |
| `payments.PaymentRefunded` | ends, publishing nothing |

**shipping.Shipment** (`example-d`), started by `shipping.ShipmentCreated`, associated by `shipmentId`, and by
`orderId` too from its start (for `billing.InvoiceIssued`). The partner job is `{jobId: shipmentId, name: customer}`,
with the service's reply webhook and reply topic; only a `poll-` customer's job is polled. Its state adds the flag
*invoiced*.

| On | It does |
|---|---|
| `shipping.ShipmentCreated` | sends `shipping.RequestLabel{jobId: shipmentId, customer}`; schedules the deadline `label-timeout` in `PARTNER_TIMEOUT`; for a `poll-` customer, sends `shipping.PollCarrier{jobId, attempt}` every `POLL_EVERY`, `attempt` 1, 2, … |
| `shipping.LabelReady` | cancels `label-timeout` and the polling; publishes `shipping.ShipmentDispatched`; when *invoiced*, schedules the deadline `deliver` in `DELIVERY_TIME`, else the deadline `invoice-timeout` in `INVOICE_DEADLINE` |
| `billing.InvoiceIssued` (by `orderId`) | flags *invoiced*; when dispatched and `deliver` is not scheduled yet, cancels `invoice-timeout` and schedules `deliver` in `DELIVERY_TIME` |
| the deadline `deliver` | sends `shipping.MarkDelivered{shipmentId}` |
| `shipping.ShipmentDelivered` | ends |
| the deadline `label-timeout` | publishes `shipping.ShipmentCancelled{reason: TIMEOUT}`; ends |
| the deadline `invoice-timeout` | when dispatched and not *invoiced*, publishes `shipping.ShipmentCancelled{reason: NOT_INVOICED}`; ends |
| `SagaCommandFailed` | publishes `shipping.ShipmentCancelled{reason: the failure's name}`; ends; except a `shipping.PollCarrier` once the shipment is dispatched, which changes nothing (below) |
| `shipping.ShipmentCancelled` | ends |

**billing.Invoicing** (`example-e`), started by `billing.InvoiceRequested`, associated by `invoiceId`. The partner job
is `{jobId: invoiceId, name: customer}`, with the service's reply webhook and reply topic; only a `poll-` customer's
job is polled. Every command it sends carries `orderId` as routing key.

| On | It does |
|---|---|
| `billing.InvoiceRequested` | sends `billing.SubmitInvoice{jobId: invoiceId, customer}`; schedules the deadline `invoice-timeout` in `PARTNER_TIMEOUT`; for a `poll-` customer, sends `billing.PollInvoice{jobId, attempt}` every `POLL_EVERY`, `attempt` 1, 2, … |
| `billing.InvoiceReady` | cancels the deadline and the polling; when the invoice is still `PENDING`, sets it `ISSUED` with `number` `INV-<orderId>` and publishes `billing.InvoiceIssued`; ends either way |
| the deadline `invoice-timeout` | when the invoice is still `PENDING`, sets it `FAILED` with `reason` `TIMEOUT` and publishes `billing.InvoiceFailed{reason: TIMEOUT}`; ends |
| `SagaCommandFailed` | when the invoice is still `PENDING`, sets it `FAILED` with `reason` the failure's name and publishes `billing.InvoiceFailed`; ends; a failure once the invoice is issued changes nothing |
| `billing.InvoiceVoided` | ends, publishing nothing (a late `billing.InvoiceReady` finds no saga and issues nothing) |

Once a saga's outcome is known (`PaymentAuthorized` or `PaymentDeclined`, `ShipmentDispatched`, `SupplierDelivered`,
`InvoiceIssued`), a `SagaCommandFailed` of one of its poll commands changes nothing. The payment, restock and invoicing
sagas have ended by then;
the shipment saga lives on to the delivery, and a `shipping.PollCarrier` sent before the label was ready and given up
after the dispatch neither cancels the shipment nor ends the saga.

**A saga that publishes an outcome sets the status in the instance's memory before it records the event**, so a
command that follows the event never meets the old status: `payments.PaymentAuthorized` → `AUTHORIZED`;
`payments.PaymentDeclined` → `DECLINED` with its `reason`; `shipping.ShipmentDispatched` → `DISPATCHED`;
`shipping.ShipmentCancelled` → `CANCELLED` with its `reason`; `stock.RestockFailed` → `restockStatus` `FAILED` and
`restockReason` its `reason` (only under the condition of *Failing a restock* above); `billing.InvoiceIssued` →
`ISSUED` with its `number`; `billing.InvoiceFailed` → `FAILED` with its `reason`. A payment that is `DECLINED` or
`REFUNDED`, a shipment that is `CANCELLED` or `DELIVERED`, or an invoice that is `VOIDED`, `CREDITED` or `FAILED`, is
never overwritten by a saga's outcome, and the event is then not published. Two outcomes of one payment, shipment,
restock or invoicing saga can race (an event's handling
beside a deadline's, which the library runs side by side and keeps the one that commits first): an outcome that finds
another outcome of the same saga already set in memory, not committed yet, fails its handling. The library attempts
an event's handling twice in quick succession and a deadline's is left for its next claim, and by then the saga is
found as the first one left it; an event's handling that loses both attempts is parked as a saga failure, and nothing
is sent or published for it. So a status, its fact and its event always agree.

## Plain event handlers

Every service has one handler per story event (the nineteen of the Types table with `all five` in "Declared by") in its
`default` processor: it records the event for `GET /events/seen` ([http.md](http.md#get-eventsseentypecontains)) and
then applies the service's reaction, if it has one:

| Service | Event | Reaction |
|---|---|---|
| example-a | `shipping.ShipmentDispatched` / `payments.PaymentRefunded` / `stock.StockReleased` / `shipping.ShipmentCancelled` | the order's flag `dispatched` / `refunded` / `stockReleased` / `shipmentCancelled` becomes `true` |
| example-a | `billing.InvoiceIssued` | the order's `invoiced` becomes `true`, `invoiceStatus` `ISSUED`, `invoiceNumber` the event's `number` |
| example-a | `billing.InvoiceVoided` | the order's `invoiceStatus` becomes `VOIDED` |
| example-a | `billing.CreditNoteIssued` | the order's `invoiceStatus` becomes `CREDITED`, `creditNoteId` the event's |
| example-b | `orders.OrderCancelled` | releases the order's reservation, exactly as `stock.ReleaseStock` (whichever comes first releases; the other finds nothing) |
| example-b | `orders.OrderCompleted` | the order's reservation, when `RESERVED`, becomes `COMMITTED` |
| example-c | `orders.OrderCancelled` / `shipping.ShipmentDelivered` | the payment of that order: `orderCancelled` / `settled` becomes `true` |
| example-d | `payments.PaymentCaptured` / `orders.OrderCancelled` | the shipment of that order: `paid` / `orderCancelled` becomes `true` |
| example-e | `payments.PaymentCaptured` | sends `billing.IssueInvoice{invoiceId: inv-<orderId>, orderId, paymentId, customer: "", sku: "", amount}` (an invoice already known: nothing changes) |
| example-e | `orders.OrderCancelled` | the invoice of that order, when `PENDING` or `ISSUED`, is voided with `reason` `ORDER_CANCELLED` (`billing.InvoiceVoided`) |
| example-e | `payments.PaymentRefunded` | the invoice of that order: when `ISSUED`, credited with `reason` `PAYMENT_REFUNDED` (`billing.CreditNoteIssued`, credit note `cn-<orderId>`); when `PENDING`, voided with `reason` `PAYMENT_REFUNDED` |

The three billing events (`billing.InvoiceIssued`, `billing.InvoiceVoided`, `billing.CreditNoteIssued`) are recorded by
all five services; only `example-a` (above) and `example-d`'s shipment saga react to them.

A reaction to an order, payment, shipment or invoice the instance does not know does nothing. These handlers run beside the
sagas: an event a saga acts on is also recorded and reacted to here.
