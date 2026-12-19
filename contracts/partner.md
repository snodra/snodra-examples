# Partner protocol

`fake-partner` is the sandbox's external partner: a fake printer, not a Snodra service (it has no Snodra library and
never talks to a hub). One partner protocol serves five roles, and "printed" reads "done" in all of them:

| Role | Customer | Job |
|---|---|---|
| printer | `example-a` (the postcard saga) | `{jobId: <greeting id>, name}` |
| printer | `example-b` (the banner saga) | `{jobId: banner-<text>, name}` |
| supplier | `example-b` (the restock saga, [messages.md](messages.md#the-storys-sagas)) | `{jobId: restock-<restockId>, name: <sku>}` |
| payment gateway | `example-c` (the payment saga) | `{jobId: <paymentId>, name: <customer>}` |
| carrier | `example-d` (the shipment saga) | `{jobId: <shipmentId>, name: <customer>}` |
| invoicing/tax authority | `example-e` (the invoicing saga) | `{jobId: <invoiceId>, name: <customer>}` |

This page fixes its HTTP API, how it answers, and what the services send and accept. The sagas' message types are in
[messages.md, Partner sagas](messages.md#partner-sagas) and [The story's sagas](messages.md#the-storys-sagas), the
services' endpoints in [http.md, Partner sagas](http.md#partner-sagas-all-five).

`fake-partner` listens on the host port 8095 and, inside the sandbox network, at `http://fake-partner:8080`.

## Settings of the services

All five services read the same partner variables: `example-a` and `example-b` (the printer's customers) and
`example-c`, `example-d` and `example-e` (the gateway, the carrier and the invoicing authority), which take the answer
the same three ways:

| Variable | Default | Meaning |
|---|---|---|
| `PARTNER_URL` | `http://localhost:8095` | where `fake-partner` is (`http://fake-partner:8080` in the sandbox) |
| `PARTNER_WEBHOOK_SECRET` | `dev-only-partner-webhook-secret` | the shared webhook secret: a dev-only value shared with `fake-partner`, not a secret |
| `PARTNER_REPLY_WEBHOOK` | `http://localhost:<the service's HTTP port>/partner/webhook` (`/printer/webhook` on `example-a` and `example-b`) | the service's own webhook as the partner reaches it, sent with every job (`http://example-a:<port>/printer/webhook` in the sandbox; `http://example-e:8080/partner/webhook` for `example-e`) |
| `PARTNER_TOPIC` | `partner.<service>.events` | the service's own reply topic, sent with every job and consumed by the service |

## The partner's API

### POST /jobs

Submits a job. The header `Idempotency-Key` is required: the partner prints once per key, however often the same job is
submitted under it. Request:

```json
{"jobId": "banner-webhook-ada", "name": "webhook-ada",
 "replyWebhook": "http://example-b:8080/printer/webhook", "replyTopic": "partner.example-b.events"}
```

| Field | Value |
|---|---|
| `jobId` | the customer's id of the job: the greeting's `id` (postcards), `banner-<text>` (banners), `restock-<restockId>` (restocks), the `paymentId` (payments), the `shipmentId` (shipments), the `invoiceId` (invoices) |
| `name` | what is printed, and what decides how the partner answers (its prefix, below) |
| `replyWebhook` | optional: where to post the notification. It must be an absolute `http` or `https` URL whose host is one of the partner's customers (the partner's setting `PARTNER_REPLY_HOSTS`, default `localhost`; in the sandbox `example-a`, `example-b`, `example-c`, `example-d` and `example-e`); any other is refused with 400 before anything is accepted |
| `replyTopic` | optional: the topic to produce the notification to |

**No reply target means no notification.** A job with no `replyWebhook` (a `webhook-` or unprefixed name) or no
`replyTopic` (a `topic-` name) is accepted and printed, and notified to nobody: the partner has no target of its own to
fall back on. Such a customer learns that the job is printed by polling `GET /jobs/{jobId}`.

What each customer sends:

| Customer | `jobId` | `name` | Reply targets |
|---|---|---|---|
| `example-a` | the greeting's `id` | the greeting's name | `replyWebhook` and `replyTopic`, always |
| `example-b`, banners | `banner-<text>` | the banner's text, lower case | `replyWebhook` and `replyTopic`, always |
| `example-b`, restocks | `restock-<restockId>` | the SKU | `replyWebhook` and `replyTopic`, always |
| `example-c` | the `paymentId` | the customer | `replyWebhook` and `replyTopic`, always |
| `example-d` | the `shipmentId` | the customer | `replyWebhook` and `replyTopic`, always |
| `example-e` | the `invoiceId` | the customer | `replyWebhook` and `replyTopic`, always |

Answer, **200**:

```json
{"jobId": "banner-webhook-ada", "status": "ACCEPTED", "duplicate": false}
```

`duplicate` is `true` when the idempotency key was already seen: the job is accepted again and printed only once.
A missing `Idempotency-Key`, a body that is no job or a refused `replyWebhook` is a 400.

### GET /jobs/{jobId}

The partner's view of a job, for polling. Answer, **200**:

```json
{"jobId": "banner-poll-ada", "name": "poll-ada", "status": "PENDING"}
```

`status` is `PENDING`, then `DONE`, once the job is printed, whatever reply target it named or none: a `poll-` job
5 seconds (the poll delay) after it was accepted, a `silent-` or `crash-` job never, every other name (`webhook-`,
`topic-`, no known prefix) 1 second (the print delay) after it was accepted. An unknown job is a 404.

## How the partner answers, by the name's prefix

The prefix is matched on `name`, case-sensitive (the banner's `name` is lower case, so `WEBHOOK-1` shouted is printed
as `webhook-1`).

| Prefix | What the partner does |
|---|---|
| `webhook-` (and any name with none of these prefixes) | accepts the job; 1 second later (the print delay) posts the notification to `replyWebhook` (to nobody when there is none) and reads `DONE` |
| `topic-` | accepts the job; 1 second later produces the notification to `replyTopic` (to nobody when there is none) and reads `DONE` |
| `poll-` | accepts the job and tells nobody; `GET /jobs/{jobId}` answers `DONE` after the poll delay (5 s) |
| `silent-` | accepts the job and never answers, and never reads `DONE` (the saga's timeout path) |
| `crash-` | accepts the job, then stops its whole process before answering the `POST /jobs` (the caller sees the connection break; the sandbox restarts the partner). The saga's unknown-outcome path |

## The notification

What the partner tells its customer when a job is printed, the same on the webhook and on the topic:

```json
{"deliveryId": "printed-banner-webhook-ada-0d5f9b8e-3c1a-4f2b-9e6d-7a8b9c0d1e2f:1", "jobId": "banner-webhook-ada",
 "name": "webhook-ada"}
```

`deliveryId` is `printed-<jobId>-<Idempotency-Key>`, one per print: every repeat of one notification (a retried webhook
call or produce) carries the same id, and a job id printed again under a new key (a banner text shouted again after
its banner ended) gets a new one. The customer applies a delivery once by this id, whichever way it comes.

### The webhook

`POST <replyWebhook>` with the notification as the body, `Content-Type: application/json`, and the header
`X-Snodra-Signature: sha256=<hex>`: the HMAC-SHA256 of the raw body bytes, keyed by the shared secret, in lowercase
hexadecimal. `example-a` and `example-b` serve it at `/printer/webhook`, `example-c`, `example-d` and `example-e` at
`/partner/webhook`.

The service verifies it with its library's webhook verifier, on the raw body before reading it. Either header
verifies a request:

- `X-Snodra-Webhook-Secret: <secret>`: the secret itself;
- `X-Snodra-Signature: sha256=<hex>`: the HMAC above; the `sha256=` prefix is optional and the case of the hex digits
  does not matter.

Header names are case-insensitive, every comparison is constant-time, and an empty configured secret verifies nothing.
The partner sends only `X-Snodra-Signature`.

The partner sends the call with a 5-second timeout and treats any answer outside 2xx, or no answer, as a failure: it
tries again 2 seconds later, at most 10 tries in all, then gives up.

### The topic record

On `replyTopic`, a Kafka record with the key `jobId`, the notification as its value (UTF-8 JSON) and no headers. The
partner retries a failed produce like a webhook call. The service consumes its topic as an external source and turns
each record into its answer event: `examples.PostcardPrinted`, `examples.BannerPrinted`, `stock.SupplierDelivered`,
`payments.GatewayAnswered`, `shipping.LabelReady` or `billing.InvoiceReady`, with `deliveryId` as the de-duplication key. The webhook and the
topic feed one external source of the service, named `partner`, so one delivery applies once over both. That event is
handed to the service's own handlers and saga inside the service and is not published to the event store; only the poll
handler publishes its `…Printed`, `…Answered` or `…Ready` event ([messages.md](messages.md#examplespostcardprinted)).

## The saga's side

Applies to the print, restock, payment, shipment and invoicing sagas alike; all of them submit with the service's
reply webhook and reply topic, and poll a `poll-` job.

- **Submit.** The saga's submit command (`examples.PrintPostcard`, `examples.PrintBanner`, `stock.OrderFromSupplier`,
  `payments.SubmitToGateway`, `shipping.RequestLabel`, `billing.SubmitInvoice`) is handled by an idempotent handler of the service that calls
  `POST /jobs` with `Idempotency-Key` set to the command's `idempotency-key` header (`<sagaId>:<seq>`, given by the
  library's saga relay), so a command the relay sends twice prints once. The job names the service's `replyWebhook`
  and `replyTopic`, whatever the name's prefix: the partner chooses the target by the prefix, not the customer.
- **Poll.** For a `poll-` name the saga sends its poll command (`examples.PollPrintJob`, `examples.PollBannerJob`,
  `stock.PollSupplier`, `payments.PollGateway`, `shipping.PollCarrier`, `billing.PollInvoice`) every 2 seconds with
  `attempt` 1, 2, …, and its handler calls `GET /jobs/{jobId}` once per attempt (idempotent by `jobId` and `attempt`)
  and publishes the saga's answer event (`…Printed`, `stock.SupplierDelivered`, `payments.GatewayAnswered`,
  `shipping.LabelReady`, `billing.InvoiceReady`) when the status is `DONE`. A 404 does nothing. A `webhook-`, `topic-`
  or unprefixed job is not polled: its answer arrives on the webhook or the reply topic.
- **Timeout.** The saga gives the partner 30 seconds from its start; then it publishes its failure (the `…Failed`
  event, `stock.RestockFailed`, `payments.PaymentDeclined`, `shipping.ShipmentCancelled`, `billing.InvoiceFailed`) with
  `reason` `TIMEOUT` and ends ([messages.md, The story's sagas](messages.md#the-storys-sagas) for the story's sagas). The
  answer event ends it earlier and cancels its deadlines.
- **The partner's errors**, as the handler classifies them: the connection was never made (refused, connect timeout,
  unknown host), a 5xx or a 429 are retryable (the saga relay sends the command again later); another 4xx is a
  permanent failure; a connection that broke **after** the submit went out (a `crash-` job) leaves the outcome unknown,
  so nobody calls again by itself and the saga is told `UNKNOWN_OUTCOME`, publishes its failure with that `reason` and
  ends. A failed poll is always retryable.
- **Client timeouts:** 3 seconds to connect, 5 seconds to read.
