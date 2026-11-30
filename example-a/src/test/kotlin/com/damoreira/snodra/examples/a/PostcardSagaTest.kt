package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.saga.SagaCommandFailed
import com.damoreira.snodra.messaging.test.SagaTestFixture
import java.time.Duration
import java.time.Instant
import kotlin.test.Test

class PostcardSagaTest {
    private val t0 = Instant.parse("2026-11-30T10:00:00Z")

    private fun saga() = SagaTestFixture(PostcardSaga::class).givenCurrentTime(t0)
    private fun delivered(id: String, name: String) = GreetingDelivered(id, name, t0.toString())

    @Test
    fun `a greeting sends PrintPostcard and schedules the 30 second timeout`() {
        saga().whenEvent(delivered("g1", "webhook-ada"))
            .expectActiveSagas(1)
            .expectAssociation("jobId", "g1")
            .expectDispatchedCommands(PrintPostcard("g1", "webhook-ada"))
            .expectScheduledDeadline("print-timeout", t0.plusSeconds(30))
    }

    @Test
    fun `a printed postcard ends the saga and cancels the timeout`() {
        saga().givenEvents(delivered("g1", "webhook-ada"))
            .whenEvent(PostcardPrinted("g1", "webhook-ada"))
            .expectSagaEnded()
            .expectNoScheduledDeadlines()
            .expectDispatchedCommands()
            .expectPublishedEvents()
    }

    @Test
    fun `a printed postcard of another job leaves the saga alone`() {
        saga().givenEvents(delivered("g1", "webhook-ada"))
            .whenEvent(PostcardPrinted("g2", "webhook-bob"))
            .expectActiveSagas(1)
    }

    @Test
    fun `a poll- name polls every 2 seconds with a growing attempt until the partner reports`() {
        saga().givenEvents(delivered("g1", "poll-ada"))
            .expectScheduledDeadline("poll-partner", t0.plusSeconds(2))
            .whenTimeElapses(Duration.ofSeconds(5))
            .expectDispatchedCommands(PollPrintJob("g1", 1), PollPrintJob("g1", 2))
            .expectScheduledDeadline("poll-partner", t0.plusSeconds(6))
            .whenEvent(PostcardPrinted("g1", "poll-ada"))
            .expectSagaEnded()
            .expectNoScheduledDeadlines()
    }

    @Test
    fun `a partner that never answers fails the postcard with TIMEOUT after 30 seconds`() {
        saga().givenEvents(delivered("g1", "silent-ada"))
            .whenTimeElapses(Duration.ofSeconds(29))
            .expectActiveSagas(1)
            .expectPublishedEvents()
            .whenTimeElapses(Duration.ofSeconds(1))
            .expectPublishedEvents(PostcardFailed("g1", "silent-ada", "TIMEOUT"))
            .expectSagaEnded()
            .expectNoScheduledDeadlines()
    }

    @Test
    fun `an unknown outcome fails the postcard with UNKNOWN_OUTCOME and cancels the timeout`() {
        saga().givenEvents(delivered("g1", "crash-ada"))
            .whenCommandFailed(PrintPostcard("g1", "crash-ada"), SagaCommandFailed.Reason.UNKNOWN_OUTCOME, "the partner crashed")
            .expectPublishedEvents(PostcardFailed("g1", "crash-ada", "UNKNOWN_OUTCOME"))
            .expectSagaEnded()
            .expectNoScheduledDeadlines()
    }
}
