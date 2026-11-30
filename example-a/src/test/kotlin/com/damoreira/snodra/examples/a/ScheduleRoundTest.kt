package com.damoreira.snodra.examples.a

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

class ScheduleRoundTest {
    @Test
    fun `a round's value is the service, the process's run and the round`() {
        val run = Schedule.newRun()
        val v = Schedule.roundValue("example-a", run, 7)
        assertTrue(Regex("example-a-[0-9a-f]{6}-r[0-9]+").matches(v), v)
        assertTrue(v.endsWith("-r7"), v)
    }

    @Test
    fun `two runs differ`() {
        val runs = (1..20).map { Schedule.newRun() }.toSet()
        assertNotEquals(1, runs.size)
    }

    @Test
    fun `the toy value carries the partner prefix on example-a and example-b only`() {
        val v = "example-a-3fa9c1-r4"
        assertEquals("webhook-$v", Schedule.toyValue("example-a", v, 4))
        assertEquals("poll-$v", Schedule.toyValue("example-b", v, 5))
        assertEquals("topic-$v", Schedule.toyValue("example-b", v, 6))
        assertEquals(v, Schedule.toyValue("example-a", v, 7))
        assertEquals(v, Schedule.toyValue("example-c", v, 4))
    }
}
