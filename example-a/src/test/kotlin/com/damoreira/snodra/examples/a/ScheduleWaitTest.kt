package com.damoreira.snodra.examples.a

import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking
import java.time.Duration
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * The schedule starts once any hub has confirmed the registration (`HubConnections.connected`: at least one hub live, its
 * `RegisterAck` received), not once every configured hub has: one hub down must not keep it from starting.
 */
class ScheduleWaitTest {
    @Test
    fun `with no live hub the wait ends false at its timeout`() = runBlocking {
        assertFalse(Schedule.awaitAnyHub(MutableStateFlow(false), Duration.ofMillis(100)))
    }

    @Test
    fun `one live hub is enough, also when it goes live during the wait`() = runBlocking {
        assertTrue(Schedule.awaitAnyHub(MutableStateFlow(true), Duration.ofMillis(100)))
        val connected = MutableStateFlow(false)
        val waiting = async { Schedule.awaitAnyHub(connected, Duration.ofSeconds(5)) }
        delay(50)
        connected.value = true
        assertTrue(waiting.await())
    }
}
