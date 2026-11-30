package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.test.InMemoryBuses
import kotlinx.coroutines.runBlocking
import kotlin.test.Test
import kotlin.test.assertEquals

class OrderFactsTest {
    private val settings = Settings("example-a", "host-1", "example-b", PartnerSettings("http://p", "s", "http://w", "t"))
    private val buses = InMemoryBuses(typePrefix = "examples")
    private val orders = Orders(buses, buses.emitter)
    private val handler = OrderFactsHandler(settings, orders)

    init {
        buses.register(orders, handler)
    }

    @Test
    fun `an unknown order is UNKNOWN with no facts`() = runBlocking {
        assertEquals(OrderFactsAnswer("example-a", "host-1", "o1", "UNKNOWN", emptyList()), buses.send(OrderFacts("o1")))
    }

    @Test
    fun `a placed order answers its status and the events published for it`() = runBlocking {
        buses.send(PlaceOrder("o1", "ada", "widget", 1))
        buses.send(ConfirmOrder("o1"))
        val placed = buses.published[0].event as OrderPlaced
        val confirmed = buses.published[1].event as OrderConfirmed
        assertEquals(
            OrderFactsAnswer(
                "example-a", "host-1", "o1", "CONFIRMED",
                listOf(Fact("orders.OrderPlaced", placed.at), Fact("orders.OrderConfirmed", confirmed.at)),
            ),
            buses.send(OrderFacts("o1")),
        )
    }

    @Test
    fun `a scatter-gather on the in-memory buses has this instance's part`() = runBlocking {
        val gather = SharedCaller(buses).facts("o1")
        assertEquals(0, gather.failed)
        assertEquals(OrderFactsAnswer("example-a", "host-1", "o1", "UNKNOWN", emptyList()), gather.parts.single().result)
    }
}
