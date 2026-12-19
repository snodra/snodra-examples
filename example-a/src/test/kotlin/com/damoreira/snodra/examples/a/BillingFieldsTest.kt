package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.QueryBus
import com.damoreira.snodra.messaging.ScatterOptions
import com.damoreira.snodra.messaging.ScatterResult
import com.damoreira.snodra.messaging.SendOptions
import com.damoreira.snodra.messaging.StreamOptions
import com.damoreira.snodra.messaging.SubscriptionOptions
import com.damoreira.snodra.messaging.SubscriptionResult
import com.damoreira.snodra.messaging.api.Query
import com.damoreira.snodra.messaging.api.StreamingQuery
import com.damoreira.snodra.messaging.api.SubscriptionQuery
import com.damoreira.snodra.messaging.codec.JsonCodec
import com.damoreira.snodra.messaging.test.InMemoryBuses
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.runBlocking
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs

/**
 * The invoice fields of example-a's orders and their reactions to the shared billing events (contracts/messages.md,
 * "Orders (example-a)" and "Plain event handlers"), and `GET /orders/{orderId}` asking `billing.GetInvoice` through the
 * hub: the reply fills the three invoice strings when its status is not `UNKNOWN`, and any failure keeps the local values.
 */
class BillingFieldsTest {
    private val buses = InMemoryBuses(typePrefix = "examples")
    private val orders = Orders(buses, buses.emitter)
    private val seen = EventsSeen(JsonCodec())
    private val story = StoryEvents(seen, orders)

    init {
        buses.register(orders, seen, story)
    }

    private fun place(id: String = "o1"): OrderStatus = runBlocking { buses.send(PlaceOrder(id, "ada", "widget", 1)) }

    private val at = "2026-11-30T12:00:04.000Z"

    private fun issued(orderId: String = "o1", number: String = "INV-o1") =
        InvoiceIssued("inv-$orderId", orderId, "ada", "widget", 10, number, at)

    private fun queryBus(reply: suspend (GetInvoice) -> Invoice): InvoiceQueryBus =
        InvoiceQueryBus(buses, reply)

    private fun controller(queryBus: QueryBus) = OrdersController(OrderCaller(buses, queryBus))

    @Test
    fun `an order starts with no invoice fields`() {
        place("o1")
        val order = orders.of("o1")
        assertEquals(false, order.invoiced)
        assertEquals("", order.invoiceStatus)
        assertEquals("", order.invoiceNumber)
        assertEquals("", order.creditNoteId)
        val unknown = Order.unknown("nope")
        assertEquals(false, unknown.invoiced)
        assertEquals("", unknown.invoiceStatus)
        assertEquals("", unknown.invoiceNumber)
        assertEquals("", unknown.creditNoteId)
    }

    @Test
    fun `InvoiceIssued sets invoiced, the status ISSUED and the number`() = runBlocking {
        place("o1")
        buses.publish(issued(), "o1")
        val order = orders.of("o1")
        assertEquals(true, order.invoiced)
        assertEquals("ISSUED", order.invoiceStatus)
        assertEquals("INV-o1", order.invoiceNumber)
        assertEquals("", order.creditNoteId)
        assertEquals(1, seen.seen("billing.InvoiceIssued", "INV-o1").size)
    }

    @Test
    fun `InvoiceVoided sets the status VOIDED and keeps the rest`() = runBlocking {
        place("o1")
        buses.publish(issued(), "o1")
        buses.publish(InvoiceVoided("inv-o1", "o1", "ORDER_CANCELLED", at), "o1")
        val order = orders.of("o1")
        assertEquals(true, order.invoiced)
        assertEquals("VOIDED", order.invoiceStatus)
        assertEquals("INV-o1", order.invoiceNumber)
        assertEquals("", order.creditNoteId)
        assertEquals(1, seen.seen("billing.InvoiceVoided", "ORDER_CANCELLED").size)
    }

    @Test
    fun `CreditNoteIssued sets the status CREDITED and the credit note id`() = runBlocking {
        place("o1")
        buses.publish(issued(), "o1")
        buses.publish(CreditNoteIssued("cn-o1", "inv-o1", "o1", 10, "PAYMENT_REFUNDED", at), "o1")
        val order = orders.of("o1")
        assertEquals(true, order.invoiced)
        assertEquals("CREDITED", order.invoiceStatus)
        assertEquals("INV-o1", order.invoiceNumber)
        assertEquals("cn-o1", order.creditNoteId)
        assertEquals(1, seen.seen("billing.CreditNoteIssued", "cn-o1").size)
    }

    @Test
    fun `the billing reactions leave an order the instance does not know alone`() = runBlocking {
        buses.publish(issued("nope", "INV-nope"), "nope")
        buses.publish(InvoiceVoided("inv-nope", "nope", "ORDER_CANCELLED", at), "nope")
        buses.publish(CreditNoteIssued("cn-nope", "inv-nope", "nope", 10, "PAYMENT_REFUNDED", at), "nope")
        assertEquals(Order.unknown("nope"), orders.of("nope"))
    }

    @Test
    fun `PalindromeChecked is recorded by the default processor`() = runBlocking {
        buses.publish(PalindromeChecked("level", true, at), "level")
        val recorded = seen.seen("examples.PalindromeChecked", "level")
        assertEquals(1, recorded.size)
        assertEquals("examples.PalindromeChecked", recorded.single().type)
    }

    @Test
    fun `GET orders asks billing GetInvoice with inv-orderId and fills the invoice fields from the reply`() = runBlocking {
        place("o1")
        val bus = queryBus { Invoice("inv-o1", "o1", "pay-o1", "ada", "widget", 10, "CREDITED", "INV-o1", "PAYMENT_REFUNDED", "cn-o1", at) }
        val order = controller(bus).get("o1")
        assertEquals("CREDITED", order.invoiceStatus)
        assertEquals("INV-o1", order.invoiceNumber)
        assertEquals("cn-o1", order.creditNoteId)
        assertEquals(false, order.invoiced)
        assertEquals("inv-o1", bus.sent?.invoiceId)
        assertEquals("o1", bus.routingKey)
    }

    @Test
    fun `GET orders keeps the local invoice fields when billing answers UNKNOWN`() = runBlocking {
        place("o1")
        buses.publish(issued(), "o1")
        val unknownInvoice = Invoice("inv-o1", "", "", "", "", 0, "UNKNOWN", "REMOTE", "", "REMOTE-CN", "")
        val order = controller(queryBus { unknownInvoice }).get("o1")
        assertEquals(true, order.invoiced)
        assertEquals("ISSUED", order.invoiceStatus)
        assertEquals("INV-o1", order.invoiceNumber)
        assertEquals("", order.creditNoteId)
        assertEquals("o1", order.orderId)
    }

    @Test
    fun `GET orders keeps the local invoice fields when the billing query fails`() = runBlocking {
        place("o1")
        buses.publish(issued(), "o1")
        val failure: suspend (GetInvoice) -> Invoice = { throw IllegalStateException("the billing service is not running") }
        val order = controller(queryBus(failure)).get("o1")
        assertEquals(true, order.invoiced)
        assertEquals("ISSUED", order.invoiceStatus)
        assertEquals("INV-o1", order.invoiceNumber)
        assertEquals("", order.creditNoteId)
        assertEquals("o1", order.orderId)
    }

    @Test
    fun `GET orders still answers 404 for an order it does not know, without asking billing`() = runBlocking {
        var asked = false
        val bus = queryBus {
            asked = true
            error("must not ask billing for an unknown order")
        }
        val error = assertFailsWith<ApiError> { controller(bus).get("nope") }
        assertEquals("NOT_FOUND", error.code)
        assertEquals(false, asked)
    }

    @Test
    fun `the list and the watch carry the locally recorded invoice fields`() = runBlocking {
        place("o1")
        buses.publish(issued(), "o1")
        val controller = controller(queryBus { error("the list and watch must not ask billing") })
        val listed = assertIs<OrderList>(controller.list("o", take = 0, credit = 8))
        assertEquals("ISSUED", listed.items.single().invoiceStatus)
        assertEquals("INV-o1", listed.items.single().invoiceNumber)
        val watch = controller.watch("o1", updates = 0, timeoutMs = 1000)
        assertEquals("ISSUED", watch.initial.invoiceStatus)
        assertEquals("INV-o1", watch.initial.invoiceNumber)
    }

    /** Delegates every other query to [delegate]; for `billing.GetInvoice` answers [reply] and records what was sent. */
    private class InvoiceQueryBus(
        private val delegate: InMemoryBuses,
        private val reply: suspend (GetInvoice) -> Invoice,
    ) : QueryBus {
        var sent: GetInvoice? = null
        var routingKey: String? = null

        override suspend fun <R> send(query: Query<R>): R = send(query, SendOptions())

        @Suppress("UNCHECKED_CAST")
        override suspend fun <R> send(query: Query<R>, options: SendOptions): R {
            if (query is GetInvoice) {
                sent = query
                routingKey = options.routingKey
                return reply(query) as R
            }
            return delegate.send(query, options)
        }

        override suspend fun <R> scatterGather(query: Query<R>, options: ScatterOptions): ScatterResult<R> =
            delegate.scatterGather(query, options)

        override fun <R> stream(query: StreamingQuery<R>, options: StreamOptions): Flow<R> =
            delegate.stream(query, options)

        override suspend fun <I, U> subscribe(query: SubscriptionQuery<I, U>, options: SubscriptionOptions): SubscriptionResult<I, U> =
            delegate.subscribe(query, options)
    }
}
