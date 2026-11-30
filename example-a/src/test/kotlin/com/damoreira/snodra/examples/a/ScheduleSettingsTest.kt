package com.damoreira.snodra.examples.a

import java.time.Duration
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ScheduleSettingsTest {
    private fun settings(vararg vars: Pair<String, String>): ScheduleSettings = ScheduleSettings.from(mapOf(*vars)::get)

    private fun refused(vararg vars: Pair<String, String>): String =
        assertFailsWith<IllegalArgumentException> { settings(*vars) }.message.orEmpty()

    @Test
    fun `the defaults are on, 30 s and 60 s`() {
        val s = settings()
        assertTrue(s.enabled)
        assertEquals(Duration.ofSeconds(30), s.min)
        assertEquals(Duration.ofSeconds(60), s.max)
        assertEquals("30s" to "60s", s.minText to s.maxText)
    }

    @Test
    fun `off switches the schedule off`() {
        assertFalse(settings("EXAMPLES_SCHEDULE" to "off").enabled)
    }

    @Test
    fun `a switch that is neither on nor off is refused`() {
        assertTrue(refused("EXAMPLES_SCHEDULE" to "maybe").startsWith("EXAMPLES_SCHEDULE: "))
    }

    @Test
    fun `a duration that is none is refused`() {
        assertTrue(refused("EXAMPLES_SCHEDULE_MIN" to "abc").startsWith("EXAMPLES_SCHEDULE_MIN: "))
    }

    @Test
    fun `a minimum above the maximum is refused`() {
        val message = refused("EXAMPLES_SCHEDULE_MIN" to "90s", "EXAMPLES_SCHEDULE_MAX" to "60s")
        assertTrue(message.startsWith("EXAMPLES_SCHEDULE_MIN: "), message)
    }

    @Test
    fun `milliseconds and seconds are read`() {
        val s = settings("EXAMPLES_SCHEDULE_MIN" to "500ms", "EXAMPLES_SCHEDULE_MAX" to "2s")
        assertEquals(Duration.ofMillis(500), s.min)
        assertEquals(Duration.ofSeconds(2), s.max)
    }
}
