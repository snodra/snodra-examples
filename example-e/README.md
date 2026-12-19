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
- **Its own traffic**: the built-in schedule, the same eleven steps as every service
  ([contracts/http.md](../contracts/http.md#get-schedule)).

The invoice domain of the order story (`billing`), its `billing.Invoicing` saga and the partner's answers on
`POST /partner/webhook` are being added: until then the schedule's two story steps fail, `examples.OrderFacts` answers
`UNKNOWN`, and the webhook verifies a delivery and answers 501.

## Tests

`npm install` then `npm test` (no Docker): `tsc`, then `node --test tests/*.test.mjs`.
