package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.EventBus
import com.damoreira.snodra.messaging.SubscriptionOptions
import com.damoreira.snodra.messaging.api.Event
import com.damoreira.snodra.messaging.external.RetryableExternalException
import com.damoreira.snodra.messaging.test.InMemoryBuses
import kotlinx.coroutines.flow.take
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import java.time.Duration
import java.time.Instant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertTrue

class OrdersTest {
    private val buses = InMemoryBuses(typePrefix = "examples")
    private val orders = Orders(buses, buses.emitter).also { buses.register(it) }

    private fun place(id: String, quantity: Int = 2) = runBlocking { buses.send(PlaceOrder(id, "ada", "widget", quantity)) }
    private fun types() = buses.published.map { it.type }

    @Test
    fun `placing records PLACED with the amount and publishes OrderPlaced keyed by the order id`() {
        assertEquals(OrderStatus("o1", "PLACED"), place("o1", quantity = 3))

        assertEquals(Order("o1", "ada", "widget", 3, 30, "PLACED", "", "", false, false, false, false, false, "", "", ""), orders.of("o1"))
        val published = buses.published.single()
        assertEquals("orders.OrderPlaced", published.type)
        assertEquals("o1", published.key)
        val event = assertIs<OrderPlaced>(published.event)
        assertEquals(OrderPlaced("o1", "ada", "widget", 3, 30, event.at), event)
        assertTrue(event.at.endsWith("Z"), event.at)
        Instant.parse(event.at)
    }

    @Test
    fun `placing the same id again answers its status and publishes nothing`() = runBlocking {
        place("o1")
        buses.send(ConfirmOrder("o1"))
        assertEquals(OrderStatus("o1", "CONFIRMED"), buses.send(PlaceOrder("o1", "bob", "other", 9)))
        assertEquals(listOf("orders.OrderPlaced", "orders.OrderConfirmed"), types())
        assertEquals("ada", orders.of("o1").customer)
    }

    @Test
    fun `confirm moves PLACED to CONFIRMED and publishes OrderConfirmed, once`() = runBlocking {
        place("o1")
        assertEquals(OrderStatus("o1", "CONFIRMED"), buses.send(ConfirmOrder("o1")))
        assertEquals(OrderStatus("o1", "CONFIRMED"), buses.send(ConfirmOrder("o1")))
        assertEquals(listOf("orders.OrderPlaced", "orders.OrderConfirmed"), types())
        assertEquals("o1", buses.published.last().key)
    }

    @Test
    fun `complete of a PLACED order changes nothing, of a CONFIRMED one completes it`() = runBlocking {
        place("o1")
        assertEquals(OrderStatus("o1", "PLACED"), buses.send(CompleteOrder("o1")))
        assertEquals(listOf("orders.OrderPlaced"), types())
        buses.send(ConfirmOrder("o1"))
        assertEquals(OrderStatus("o1", "COMPLETED"), buses.send(CompleteOrder("o1")))
        assertEquals("orders.OrderCompleted", types().last())
    }

    @Test
    fun `cancel of a CONFIRMED order cancels it with its reason and detail, and keeps the first ones`() = runBlocking {
        place("o1")
        buses.send(ConfirmOrder("o1"))
        assertEquals(OrderStatus("o1", "CANCELLED"), buses.send(CancelOrder("o1", "STEP_FAILED", "payments.CapturePayment: FAILED")))
        assertEquals(OrderStatus("o1", "CANCELLED"), buses.send(CancelOrder("o1", "REQUESTED", "")))
        val order = orders.of("o1")
        assertEquals(Triple("CANCELLED", "STEP_FAILED", "payments.CapturePayment: FAILED"), Triple(order.status, order.reason, order.detail))
        val cancelled = assertIs<OrderCancelled>(buses.published.last().event)
        assertEquals(OrderCancelled("o1", "STEP_FAILED", "payments.CapturePayment: FAILED", cancelled.at), cancelled)
        assertEquals(1, types().count { it == "orders.OrderCancelled" })
    }

    @Test
    fun `cancel of a COMPLETED order changes nothing`() = runBlocking {
        place("o1")
        buses.send(ConfirmOrder("o1"))
        buses.send(CompleteOrder("o1"))
        assertEquals(OrderStatus("o1", "COMPLETED"), buses.send(CancelOrder("o1", "REQUESTED", "")))
        assertEquals("", orders.of("o1").reason)
        assertTrue("orders.OrderCancelled" !in types())
    }

    @Test
    fun `commands on an unknown order answer UNKNOWN and record nothing`() = runBlocking {
        assertEquals(OrderStatus("nope", "UNKNOWN"), buses.send(CancelOrder("nope", "REQUESTED", "")))
        assertEquals(OrderStatus("nope", "UNKNOWN"), buses.send(ConfirmOrder("nope")))
        assertEquals(OrderStatus("nope", "UNKNOWN"), buses.send(CompleteOrder("nope")))
        assertEquals(Order.unknown("nope"), buses.send(GetOrder("nope")))
        assertTrue(buses.published.isEmpty())
    }

    @Test
    fun `the list is by prefix, in the order placed`() = runBlocking {
        place("b-2")
        place("a-1")
        place("b-1")
        assertEquals(listOf("b-2", "b-1"), buses.stream(ListOrders("b-")).toList().map { it.orderId })
        assertEquals(listOf("b-2", "a-1", "b-1"), buses.stream(ListOrders("")).toList().map { it.orderId })
        assertEquals(emptyList(), buses.stream(ListOrders("zzz")).toList())
    }

    @Test
    fun `the flags are set by the plain event handlers' reactions and change no status`() {
        place("o1")
        orders.flag("o1", Orders.Flag.DISPATCHED)
        orders.flag("o1", Orders.Flag.REFUNDED)
        orders.flag("o1", Orders.Flag.STOCK_RELEASED)
        orders.flag("o1", Orders.Flag.SHIPMENT_CANCELLED)
        orders.flag("unknown", Orders.Flag.DISPATCHED)
        assertEquals(Order("o1", "ada", "widget", 2, 20, "PLACED", "", "", true, true, true, true, false, "", "", ""), orders.of("o1"))
        assertEquals(Order.unknown("unknown"), orders.of("unknown"))
    }

    @Test
    fun `the facts of an order are the events published for it, oldest first`() = runBlocking {
        assertEquals("UNKNOWN" to emptyList(), orders.facts("o1"))
        place("o1")
        buses.send(ConfirmOrder("o1"))
        place("o2")
        val (status, facts) = orders.facts("o1")
        assertEquals("CONFIRMED", status)
        assertEquals(listOf("orders.OrderPlaced", "orders.OrderConfirmed"), facts.map { it.type })
        val published = buses.published.filter { it.key == "o1" }.map { it.event }
        assertEquals(listOf((published[0] as OrderPlaced).at, (published[1] as OrderConfirmed).at), facts.map { it.at })
    }

    @Test
    fun `a watch sees the creation and every status change, not a flag`() = runBlocking {
        val subscription = buses.subscribe(WatchOrder("o1"), SubscriptionOptions(timeout = Duration.ofSeconds(5)))
        assertEquals("UNKNOWN", subscription.initial.status)
        place("o1")
        orders.flag("o1", Orders.Flag.DISPATCHED)
        buses.send(ConfirmOrder("o1"))
        val updates = withTimeout(5000) { subscription.updates.take(2).toList() }
        subscription.cancel()
        assertEquals(listOf("PLACED", "CONFIRMED"), updates.map { it.status })
        assertEquals(false, updates[0].dispatched)
    }

    @Test
    fun `a command whose event cannot be published takes its change back and fails retryably, so a retry publishes again`() = runBlocking {
        val failing = FlakyEvents(buses)
        val flaky = Orders(failing, buses.emitter)

        failing.failNext = true
        val failure = assertFailsWith<RetryableExternalException> { flaky.place(PlaceOrder("o1", "ada", "widget", 1)) }
        assertIs<IllegalStateException>(failure.cause)
        assertEquals(Order.unknown("o1"), flaky.of("o1"))
        assertEquals("UNKNOWN" to emptyList(), flaky.facts("o1"))
        assertEquals(OrderStatus("o1", "PLACED"), flaky.place(PlaceOrder("o1", "ada", "widget", 1)))

        failing.failNext = true
        assertFailsWith<RetryableExternalException> { flaky.cancel(CancelOrder("o1", "REQUESTED", "")) }
        val order = flaky.of("o1")
        assertEquals(Triple("PLACED", "", ""), Triple(order.status, order.reason, order.detail))
        assertEquals(listOf("orders.OrderPlaced"), flaky.facts("o1").second.map { it.type })
        assertEquals(OrderStatus("o1", "CANCELLED"), flaky.cancel(CancelOrder("o1", "REQUESTED", "")))
        assertEquals(listOf("orders.OrderPlaced", "orders.OrderCancelled"), flaky.facts("o1").second.map { it.type })
        assertEquals(listOf("orders.OrderPlaced", "orders.OrderCancelled"), types())
    }

    /** Publishes through [delegate], except that the next publish fails when [failNext] is set. */
    private class FlakyEvents(private val delegate: EventBus) : EventBus {
        var failNext = false

        override suspend fun publish(event: Event, key: String?) {
            if (failNext) {
                failNext = false
                throw IllegalStateException("the outbox is down")
            }
            delegate.publish(event, key)
        }
    }
}
