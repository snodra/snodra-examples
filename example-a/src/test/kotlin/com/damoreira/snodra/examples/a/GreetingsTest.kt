package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.test.InMemoryBuses
import kotlinx.coroutines.runBlocking
import java.time.Instant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class GreetingsTest {
    private val buses = InMemoryBuses(typePrefix = "examples").also { it.register(Greetings(it)) }

    @Test
    fun `SendGreeting is accepted with a fresh id and publishes GreetingDelivered keyed by name`() = runBlocking {
        val accepted = buses.send(SendGreeting("Ada"))

        assertEquals("Ada", accepted.name)
        assertTrue(accepted.id.isNotBlank())
        val published = buses.published.single()
        assertEquals("examples.GreetingDelivered", published.type)
        assertEquals("Ada", published.key)
        val event = assertIs<GreetingDelivered>(published.event)
        assertEquals(accepted.id, event.id)
        assertEquals("Ada", event.name)
        assertTrue(event.at.endsWith("Z"), event.at)
        Instant.parse(event.at) // RFC 3339 in UTC
        Unit
    }

    @Test
    fun `CountGreetings counts the greetings per name, 0 for a name never greeted`() = runBlocking {
        buses.send(SendGreeting("Ada"))
        buses.send(SendGreeting("Ada"))
        buses.send(SendGreeting("Bob"))

        assertEquals(GreetingCount("Ada", 2), buses.send(CountGreetings("Ada")))
        assertEquals(GreetingCount("Bob", 1), buses.send(CountGreetings("Bob")))
        assertEquals(GreetingCount("Nobody", 0), buses.send(CountGreetings("Nobody")))
    }
}
