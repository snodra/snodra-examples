package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.EventBus
import com.damoreira.snodra.messaging.deadletter.DeadLetter
import com.damoreira.snodra.messaging.deadletter.DeadLetters
import com.damoreira.snodra.messaging.deadletter.RetryAllResult
import com.damoreira.snodra.messaging.deadletter.RetryResult
import org.springframework.http.HttpStatus
import org.springframework.stereotype.Component
import org.springframework.web.bind.annotation.DeleteMapping
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.ResponseStatus
import org.springframework.web.bind.annotation.RestController
import java.time.Instant

/** Body of `POST /audit/notes`. */
data class AuditRequest(val key: String, val text: String)

/** One dead letter: what it is, why it is parked and what it waits behind. */
data class LetterView(
    val id: String,
    val processor: String,
    val key: String?,
    val eventType: String?,
    val reason: String,
    val attempts: Int,
    val error: String,
    val blockedBy: String?,
)

/** What a retry did: the [result] and its [detail]. */
data class RetryView(val result: String, val detail: String?)

/**
 * The `audit` processor ([AuditHandler], [AuditNotifier]) and the library's [DeadLetters], over HTTP (contracts/http.md,
 * "Audit"). The sandbox is closed; a real service puts its own authorization in front of such endpoints.
 */
@RestController
class AuditController(
    private val notes: AuditNotes,
    private val audit: AuditHandler,
    private val notifier: AuditNotifier,
    private val deadLetters: DeadLetters,
) {
    @PostMapping("/audit/notes")
    @ResponseStatus(HttpStatus.ACCEPTED)
    fun publish(@RequestBody request: AuditRequest): AuditNote {
        requireRequest(request.key.isNotBlank()) { "key must not be blank" }
        return notes.publish(request.key, request.text)
    }

    @PostMapping("/audit/failing")
    fun failing(@RequestParam(required = false) on: String?): Map<String, Boolean> {
        requireRequest(on == "true" || on == "false") { "on must be true or false" }
        audit.failing = on == "true"
        return mapOf("failing" to audit.failing)
    }

    @GetMapping("/audit/handled")
    fun handled(): List<AuditNote> = audit.handled

    @GetMapping("/audit/notified")
    fun notified(): List<AuditNote> = notifier.notified

    @GetMapping("/audit/resets")
    fun resets(): List<AuditReset> = audit.resets

    @GetMapping("/audit/dead-letters")
    fun list(@RequestParam(required = false) processor: String?, @RequestParam(defaultValue = "100") limit: Int): List<LetterView> {
        requireRequest(limit >= 1) { "limit must be at least 1" }
        return admin { deadLetters.list(processor?.ifEmpty { null }, limit).map(::view) }
    }

    @GetMapping("/audit/dead-letters/count")
    fun count(@RequestParam(required = false) processor: String?): Map<String, Long> =
        admin { mapOf("count" to deadLetters.count(processor?.ifEmpty { null })) }

    /** Always 200: the result is in the body, an unknown letter included (`NotFound`). */
    @PostMapping("/audit/dead-letters/{id}/retry")
    fun retry(@PathVariable id: String): RetryView = when (val result = admin { deadLetters.retry(id) }) {
        RetryResult.Retried -> RetryView("Retried", null)
        RetryResult.Duplicate -> RetryView("Duplicate", null)
        is RetryResult.Failed -> RetryView("Failed", result.message)
        is RetryResult.Blocked -> RetryView("Blocked", result.headId)
        is RetryResult.Skipped -> RetryView("Skipped", "letter is version ${result.letterVersion}, the processor consumes version ${result.consumedVersion}")
        RetryResult.NotRetriable -> RetryView("NotRetriable", null)
        RetryResult.NotFound -> RetryView("NotFound", null)
    }

    @PostMapping("/audit/dead-letters/retry-all")
    fun retryAll(@RequestParam(defaultValue = "audit") processor: String): RetryAllResult = admin { deadLetters.retryAll(processor) }

    @DeleteMapping("/audit/dead-letters/{id}")
    fun discard(@PathVariable id: String) {
        if (!admin { deadLetters.discard(id) }) throw ApiError.notFound("no dead letter $id")
    }

    private fun view(letter: DeadLetter) = LetterView(
        letter.id, letter.processor, letter.key, letter.eventType, letter.reason.name, letter.attempts,
        "${letter.error.type}: ${letter.error.message}", letter.blockedBy,
    )

    /** A processor this instance does not run (or a letter of one) is the caller's mistake: 400. */
    private fun <T> admin(call: () -> T): T = try {
        call()
    } catch (e: IllegalArgumentException) {
        throw ApiError.badRequest(e.message ?: "unknown processor")
    }
}

/** Publishes an `examples.AuditNote` with `at` now, keyed by [key]: `POST /audit/notes`, and the built-in schedule. */
@Component
class AuditNotes(private val events: EventBus) {
    fun publish(key: String, text: String): AuditNote {
        val note = AuditNote(key, text, Instant.now().toString())
        events.publishBlocking(note, key = key)
        return note
    }
}
