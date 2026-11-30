package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.handler.EventHandler
import org.springframework.stereotype.Component
import java.util.concurrent.ConcurrentHashMap

/** How a postcard ended: [status] `PRINTED` (no [reason]) or `FAILED` with its [reason]. */
data class PostcardOutcome(val jobId: String, val status: String, val reason: String?)

/**
 * How each postcard ended, for `GET /postcards/{jobId}`: an in-memory projection of the two events the saga's story ends
 * with, in the `default` processor. A `PostcardPrinted` that came by webhook or by the partner topic is dispatched to it
 * locally by the library; one found by polling is published and consumed like any event.
 */
@Component
class Postcards {
    private val outcomes = ConcurrentHashMap<String, PostcardOutcome>()

    @EventHandler
    fun on(e: PostcardPrinted) {
        outcomes[e.jobId] = PostcardOutcome(e.jobId, "PRINTED", null)
    }

    @EventHandler
    fun on(e: PostcardFailed) {
        outcomes[e.jobId] = PostcardOutcome(e.jobId, "FAILED", e.reason)
    }

    /** The outcome of [jobId], null while the postcard is in flight or for an unknown job. */
    fun of(jobId: String): PostcardOutcome? = outcomes[jobId]
}
