package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.api.Command
import com.damoreira.snodra.messaging.api.Event
import com.damoreira.snodra.messaging.api.MessageType
import com.damoreira.snodra.messaging.api.Query
import com.damoreira.snodra.messaging.api.StreamingQuery
import com.damoreira.snodra.messaging.api.SubscriptionQuery

/*
 * The message types example-a handles, consumes or publishes, as contracts/messages.md fixes them: wire names, fields and
 * replies. Every class carries an explicit @MessageType, version 1.
 *
 * A type more than one service declares (the shared queries, the five toy events, the audit note) declares the checked-in
 * schema of contracts/schemas/ as its override: the build copies those files into snodra/schemas/ on the classpath
 * (build.gradle.kts), where the library finds them by name. The other types are this service's own, and the library
 * generates their documents.
 *
 * `at` is an RFC 3339 timestamp kept as the text it was written as, so an event this service shows (GET /events/seen,
 * GET /audit/handled) is the event as it arrived, whichever library wrote it.
 */

// ---- The toy of example-a (contracts/messages.md, "The toys") --------------------------------------------------------

/** Command owned by example-a: greet [name]. */
@MessageType("examples.SendGreeting")
data class SendGreeting(val name: String) : Command<GreetingAccepted>

/** Reply to [SendGreeting]: the greeting's new [id]. */
data class GreetingAccepted(val id: String, val name: String)

/** Query owned by example-a: how many greetings for [name] this instance handled. */
@MessageType("examples.CountGreetings")
data class CountGreetings(val name: String) : Query<GreetingCount>

/** Reply to [CountGreetings]. */
data class GreetingCount(val name: String, val count: Long)

/** Published while handling [SendGreeting], keyed by [name]; [id] is the [GreetingAccepted.id]. Shared schema. */
@MessageType("examples.GreetingDelivered")
data class GreetingDelivered(val id: String, val name: String, val at: String) : Event

// ---- The other services' toy events, which every service consumes (shared schemas) ------------------------------------

/** Published by example-b while handling `examples.Shout`: [text] in upper case. */
@MessageType("examples.TextShouted")
data class TextShouted(val text: String, val at: String) : Event

/** Published by example-b while handling `examples.Reverse`: [text] reversed. */
@MessageType("examples.TextReversed")
data class TextReversed(val text: String, val at: String) : Event

/** Published by example-c while handling `examples.RollDice`. */
@MessageType("examples.DiceRolled")
data class DiceRolled(val player: String, val value: Long, val at: String) : Event

/** Published by example-d while handling `examples.FlipCoin`: [side] is `heads` or `tails`. */
@MessageType("examples.CoinFlipped")
data class CoinFlipped(val caller: String, val side: String, val at: String) : Event

// ---- The shared queries, which all four services serve (shared schemas) ------------------------------------------------

/** Shared query: how many of [item] the answering instance holds. */
@MessageType("examples.Inventory")
data class Inventory(val item: String) : Query<InventoryLevel>

/** Reply to [Inventory]: [count] is fixed per service, [answered] counts the Inventory queries this instance answered. */
data class InventoryLevel(val service: String, val instance: String, val item: String, val count: Long, val answered: Long)

/** Shared streaming query: rows 1..[count]; with [failAt] above 0 the handler fails on that row. */
@MessageType("examples.Rows")
data class Rows(val count: Int, val failAt: Int = 0) : StreamingQuery<Row>

/** One item of a [Rows] stream. */
data class Row(val service: String, val instance: String, val n: Int)

/** Shared subscription query on the in-memory counter [name] of each instance. */
@MessageType("examples.WatchCounter")
data class WatchCounter(val name: String) : SubscriptionQuery<Counter, CounterChanged>

/** The initial result of [WatchCounter]: the answering instance's counter. */
data class Counter(val service: String, val instance: String, val name: String, val value: Long)

/** An update of [WatchCounter]: the counter [name] of [service] / [instance] now has [value]. */
data class CounterChanged(val service: String, val instance: String, val name: String, val value: Long)

/** Shared query: how many subscriptions the answering instance serves now; [scope] is reserved, always `all`. */
@MessageType("examples.OpenSubscriptions")
data class OpenSubscriptions(val scope: String = "all") : Query<SubscriptionCount>

/** Reply to [OpenSubscriptions]. */
data class SubscriptionCount(val service: String, val instance: String, val open: Long)

// ---- The audit note, which every service publishes and consumes (shared schema) ----------------------------------------

/** Published by `POST /audit/notes`, keyed by [key]; handled by the `audit` processor of every service. */
@MessageType("examples.AuditNote")
data class AuditNote(val key: String, val text: String, val at: String) : Event

// ---- The postcard saga (contracts/messages.md, "Partner sagas"): example-a's own types --------------------------------

/** Submit the postcard of [name] to the partner; [jobId] is the greeting's id. Sent by the saga. */
@MessageType("examples.PrintPostcard")
data class PrintPostcard(val jobId: String, val name: String) : Command<Unit>

/** Ask the partner about job [jobId], poll number [attempt] (from 1). Sent by the saga for a `poll-` name. */
@MessageType("examples.PollPrintJob")
data class PollPrintJob(val jobId: String, val attempt: Int) : Command<Unit>

/** The partner printed the postcard of [jobId]: reported by webhook, by the partner topic, or found by polling. */
@MessageType("examples.PostcardPrinted")
data class PostcardPrinted(val jobId: String, val name: String) : Event

/** The postcard of [jobId] was not printed: [reason] is `TIMEOUT` or the failure of a command the saga sent. */
@MessageType("examples.PostcardFailed")
data class PostcardFailed(val jobId: String, val name: String, val reason: String) : Event
