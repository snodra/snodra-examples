# example-e

The TypeScript example service: a process on the Snodra library for TypeScript, the npm package `snodra-messaging`
0.5.0, with the Kafka event store (`snodra-messaging-kafka`), the SQL message store on MySQL (`snodra-messaging-sql`)
and the OpenTelemetry instrumentation (`snodra-messaging-observability`), and an HTTP API on `node:http` (no web
framework). It serves the HTTP API of [contracts/http.md](../contracts/http.md) and the message types of
[contracts/messages.md](../contracts/messages.md), like the other example services, connected to both hubs of the
sandbox. Node 24, TypeScript compiled with `tsc`; the dependencies are the released packages from npm, pinned in
`package-lock.json`.

## What it owns

- **The palindrome toy**: the command `examples.CheckPalindrome` (replies whether `word` reads the same reversed, in
  Unicode code points, and publishes `examples.PalindromeChecked`) and the query `examples.CountPalindromes`.
- **Its share of what every service does**: the five shared queries (`examples.Inventory` answers a count of 4), the
  six toy events and the nineteen story events in its `default` processor (`GET /events/seen`), the audit notes in its
  `audit` processor and their dead letters.
- **Its ring neighbour is `example-a`**, which closes the ring: `/ring/command` and `/ring/query` send
  `examples.SendGreeting` and `examples.CountGreetings` to it by wire name.
- **The invoices of the order story** (`billing`): the commands `billing.IssueInvoice` (it asks `orders.GetOrder` and
  `payments.GetPayment` first), `billing.VoidInvoice` and `billing.CreditInvoice`, the queries `billing.GetInvoice`,
  `billing.ListInvoices` (streaming) and `billing.WatchInvoice` (subscription), the events `billing.InvoiceVoided` and
  `billing.CreditNoteIssued`, and `/invoices/**`. Its `default` processor issues the invoice of a captured payment,
  voids it for a cancelled order, and credits or voids it for a refunded payment; `examples.OrderFacts` answers the
  status of the order's invoice and the billing events published for it.
- **The invoicing saga** `billing.Invoicing`: a requested invoice is submitted to the partner as the invoicing
  authority (`billing.SubmitInvoice`), polled every 2 s for a `poll-` customer (`billing.PollInvoice`), and issued
  once the authority answers on `POST /partner/webhook`, on the reply topic `partner.example-e.events` or by the poll
  (`billing.InvoiceReady`); the 30 s deadline and a failed command fail it (`billing.InvoiceFailed`), and a voided
  invoice ends it so a late answer issues nothing.
- **Its own traffic**: the built-in schedule, the same eleven steps as every service
  ([contracts/http.md](../contracts/http.md#get-schedule)).

The `billing.Invoicing` saga and the partner's answers are on: an invoice of a `webhook-`, `topic-`, `poll-`,
`silent-` or `crash-` customer is issued, timed out or failed as [contracts/partner.md](../contracts/partner.md)
says, and `POST /partner/webhook` applies a verified delivery once, whichever way it comes.

## Tests

`npm install` then `npm test` (no Docker): `tsc`, then `node --test tests/*.test.mjs`.
