package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.MessageContext
import com.damoreira.snodra.messaging.codec.JsonCodec
import kotlin.test.Test
import kotlin.test.assertEquals

class EventsSeenTest {
    private val seen = EventsSeen(JsonCodec())
    private fun ctx(type: String) = MessageContext("m", type, "c", null, emptySet(), null, emptyMap())

    @Test
    fun `the events are kept as they arrived, filtered by type and by a text in any string value`() {
        seen.on(GreetingDelivered("id-1", "Ada", "2026-11-30T12:00:00.1Z"), ctx("examples.GreetingDelivered"))
        seen.on(DiceRolled("Ada", 4, "2026-11-30T12:00:01Z"), ctx("examples.DiceRolled"))
        seen.on(TextShouted("BOB", "2026-11-30T12:00:02Z"), ctx("examples.TextShouted"))

        assertEquals(listOf("examples.GreetingDelivered", "examples.DiceRolled"), seen.seen(null, "Ada").map { it.type })
        assertEquals(listOf("examples.DiceRolled"), seen.seen("examples.DiceRolled", null).map { it.type })
        assertEquals(1, seen.seen(null, "id-").size, "any string field matches")
        assertEquals(0, seen.seen(null, "ada").size, "case-sensitive")
        assertEquals(0, seen.seen(null, "4").size, "numbers are not strings")
        assertEquals(
            """{"id":"id-1","name":"Ada","at":"2026-11-30T12:00:00.1Z"}""",
            seen.seen("examples.GreetingDelivered", null).single().payload.toString(),
        )
    }

    @Test
    fun `only the last 200 are kept, newest last`() {
        repeat(EventsSeen.CAPACITY + 5) { seen.on(TextShouted("T$it", "2026-11-30T12:00:00Z"), ctx("examples.TextShouted")) }
        val kept = seen.seen(null, null)
        assertEquals(EventsSeen.CAPACITY, kept.size)
        assertEquals("T5", kept.first().payload.get("text").asString())
        assertEquals("T204", kept.last().payload.get("text").asString())
    }
}
