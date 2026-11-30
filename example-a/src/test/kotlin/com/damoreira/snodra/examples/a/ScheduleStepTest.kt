package com.damoreira.snodra.examples.a

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** A step records a failure, a callee's cancellation included; only the schedule's own cancellation ends the round. */
class ScheduleStepTest {
    @Test
    fun `a timeout of a callee is a failed step, not the end of the schedule`(): Unit = runBlocking {
        val view = Schedule.step("rows.stream") { withTimeout(1) { CompletableDeferred<Unit>().await() } }
        assertEquals("rows.stream", view.step)
        assertFalse(view.ok)
        assertTrue(view.error!!.contains("Timeout"), view.error)
    }

    @Test
    fun `the schedule's own cancellation ends the step`(): Unit = runBlocking {
        val started = CompletableDeferred<Unit>()
        val running = async {
            Schedule.step("toy.command") {
                started.complete(Unit)
                CompletableDeferred<Unit>().await()
            }
        }
        started.await()
        running.cancelAndJoin()
        assertTrue(running.isCancelled)
        assertFailsWith<CancellationException> { running.await() }
    }
}
