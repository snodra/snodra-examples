package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.control.ResetContext
import com.damoreira.snodra.messaging.eventstore.ResetTarget
import com.damoreira.snodra.messaging.handler.DisallowReplay
import com.damoreira.snodra.messaging.handler.EventHandler
import com.damoreira.snodra.messaging.handler.ProcessingGroup
import com.damoreira.snodra.messaging.handler.ResetHandler
import org.slf4j.LoggerFactory
import org.springframework.stereotype.Component
import java.util.concurrent.CopyOnWriteArrayList

/**
 * The `audit` processor: its own Kafka consumer (group `example-a.audit`), its own markers and dead letters. It consumes every
 * service's `examples.AuditNote` (contracts/http.md, "Audit").
 *
 * The handler fails on a note whose text starts with [FAIL] (always) or with [POISON] while [failing] is on: the note becomes a
 * dead letter, and the later notes of its key are parked behind it (`SEQUENCED`) while other keys flow. [handled] is what it
 * handled, in order, in memory; a reset replays the notes of its range, so they are listed again. [onReset] (its
 * `@ResetHandler`) records each reset in [resets] before the replay starts; a real projection would clear itself there.
 */
@Component
@ProcessingGroup("audit")
class AuditHandler {
    private val log = LoggerFactory.getLogger(AuditHandler::class.java)
    private val notes = CopyOnWriteArrayList<AuditNote>()
    private val resetLog = CopyOnWriteArrayList<AuditReset>()

    /** The failure switch (`POST /audit/failing?on=`): while on, a note whose text starts with [POISON] fails. */
    @Volatile
    var failing = false

    val handled: List<AuditNote> get() = notes.toList()

    val resets: List<AuditReset> get() = resetLog.toList()

    @EventHandler
    fun on(note: AuditNote) {
        check(!note.text.startsWith(FAIL)) { "the note ${note.text} fails on purpose" }
        check(!(failing && note.text.startsWith(POISON))) { "the audit processor is failing on demand (key=${note.key} text=${note.text})" }
        notes += note
        log.info("audited key={} text={}", note.key, note.text)
    }

    @ResetHandler
    fun onReset(ctx: ResetContext) {
        val target = when (val t = ctx.target) {
            ResetTarget.Earliest -> "earliest"
            ResetTarget.Latest -> "latest"
            is ResetTarget.Timestamp -> "timestamp ${t.timestampMs}"
            is ResetTarget.Positions -> "offsets ${t.positions}"
        }
        resetLog += AuditReset(ctx.operationId, target, ctx.ranges.map { AuditRange(it.segment.toInt(), it.from.toLong(), it.until.toLong()) })
        log.info("audit reset {} to {}, replaying {}", ctx.operationId, target, ctx.ranges)
    }

    companion object {
        /** A note whose text starts with this always fails. */
        const val FAIL = "fail-"

        /** While [failing] is on, a note whose text starts with this fails. */
        const val POISON = "poison"
    }
}

/** One reset of the `audit` processor as `GET /audit/resets` shows it. */
data class AuditReset(val operationId: String, val target: String, val ranges: List<AuditRange>)

/** A replayed range: offsets `from <= offset < until` of [partition]. */
data class AuditRange(val partition: Int, val from: Long, val until: Long)

/**
 * The `audit` processor's side effect that must happen once (it would notify someone of each note), so it is
 * `@DisallowReplay`: a reset of `audit` replays [AuditHandler] but not this. [notified] is what it handled, in memory, each
 * note once: a note the processor attempts again (after [AuditHandler] failed on it) is not added twice.
 */
@Component
@ProcessingGroup("audit")
class AuditNotifier {
    private val notes = LinkedHashSet<AuditNote>() // guarded by `this`

    val notified: List<AuditNote> @Synchronized get() = notes.toList()

    @DisallowReplay
    @EventHandler
    @Synchronized
    fun on(note: AuditNote) {
        notes += note
    }
}
