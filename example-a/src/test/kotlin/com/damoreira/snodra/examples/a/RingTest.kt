package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.codec.JsonCodec
import com.damoreira.snodra.messaging.codec.MessageTypeResolver
import com.damoreira.snodra.messaging.test.InMemoryBuses
import kotlinx.coroutines.runBlocking
import tools.jackson.databind.node.JsonNodeFactory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith

class RingTest {
    private val resolver = MessageTypeResolver("examples")
    private fun payload(field: String, value: String) = JsonNodeFactory.instance.objectNode().put(field, value)

    @Test
    fun `the ring has every service and each by-name class carries the wire name of its row`() {
        assertEquals(setOf("example-a", "example-b", "example-c", "example-d", "example-e"), RING.keys)
        for ((service, toy) in RING) {
            assertEquals(toy.command, resolver.typeNameOf(toy.commandOf(payload(toy.field, "x"))::class), service)
            assertEquals(toy.query, resolver.typeNameOf(toy.queryOf(payload(toy.field, "x"))::class), service)
        }
        val e = RING.getValue("example-e")
        assertEquals("examples.CheckPalindrome", e.command)
        assertEquals("examples.CountPalindromes", e.query)
        assertEquals("word", e.field)
    }

    @Test
    fun `a by-name message is written as its JSON payload and a reply is read as it is`() {
        val codec = JsonCodec()
        assertEquals("""{"text":"Ada"}""", String(codec.encode(ShoutByName(payload("text", "Ada")))))
        assertEquals("""{"player":"Ada","value":4}""", String(codec.encode(codec.decode("""{"player":"Ada","value":4}""".toByteArray(), JsonReply::class))))
    }

    @Test
    fun `a by-name command reaches the handler of its wire name and its reply comes back as JSON`() = runBlocking {
        val buses = InMemoryBuses(typePrefix = "examples").also { it.register(Greetings(it)) }

        val accepted = buses.send(SendGreetingByName(payload("name", "Ada"))).json
        assertEquals("Ada", accepted.get("name").asString())
        val count = buses.send(CountGreetingsByName(payload("name", "Ada"))).json
        assertEquals("""{"name":"Ada","count":1}""", count.toString())
    }

    @Test
    fun `a neighbour outside the ring is refused at startup`() {
        assertFailsWith<IllegalArgumentException> {
            Settings("example-a", "local", "example-x", PartnerSettings("http://p", "s", "http://w", "t"))
        }
    }
}
