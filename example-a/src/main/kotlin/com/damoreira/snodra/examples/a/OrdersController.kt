package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.CommandBus
import com.damoreira.snodra.messaging.QueryBus
import com.damoreira.snodra.messaging.SendOptions
import com.damoreira.snodra.messaging.StreamOptions
import com.damoreira.snodra.messaging.SubscriptionOptions
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.take
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.withTimeoutOrNull
import org.slf4j.LoggerFactory
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.stereotype.Component
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController
import tools.jackson.databind.JsonNode
import java.time.Duration
import java.util.UUID

/** `GET /orders`'s answer: the orders in the order they arrived, and their number. */
data class OrderList(val items: List<Order>, val count: Int)

/** `GET /orders/{orderId}/watch`'s answer: the initial order, the updates that arrived, and whether all asked for came. */
data class OrderWatch(val initial: Order, val updates: List<Order>, val complete: Boolean)

/**
 * The orders' HTTP side (contracts/http.md, "The story"): place, cancel, read, list and watch an order. The requests go
 * through [OrderCaller], which the built-in schedule calls too.
 */
@RestController
class OrdersController(private val caller: OrderCaller) {

    /** Places an order; `orderId` is made as `ord-<uuid>` when the body has none. 202 with the reply. */
    @PostMapping("/orders")
    suspend fun place(@RequestBody body: JsonNode): ResponseEntity<OrderStatus> {
        val customer = textField(body, "customer")
        val sku = textField(body, "sku")
        val quantity = intField(body, "quantity", min = 1)
        val orderId = if (body.has("orderId")) textField(body, "orderId") else null
        return ResponseEntity.status(HttpStatus.ACCEPTED).body(caller.place(orderId, customer, sku, quantity))
    }

    /** Cancels the order on request (`REQUESTED`); 404 for an order this instance does not know. */
    @PostMapping("/orders/{orderId}/cancel")
    suspend fun cancel(@PathVariable orderId: String): OrderStatus {
        val reply = caller.cancel(id(orderId))
        if (reply.status == Order.UNKNOWN) throw ApiError.notFound("no order $orderId")
        return reply
    }

    @GetMapping("/orders/{orderId}")
    suspend fun get(@PathVariable orderId: String): Order {
        val order = caller.get(id(orderId))
        if (order.status == Order.UNKNOWN) throw ApiError.notFound("no order $orderId")
        return caller.withInvoiceOf(order)
    }

    /** The orders whose id starts with [prefix], collected from the stream; [take] above 0 stops after that many. */
    @GetMapping("/orders")
    suspend fun list(
        @RequestParam(defaultValue = "") prefix: String,
        @RequestParam(defaultValue = "0") take: Int,
        @RequestParam(defaultValue = "64") credit: Int,
    ): OrderList {
        requireRequest(take >= 0) { "take must not be negative" }
        requireRequest(credit >= 1) { "credit must be at least 1" }
        return caller.list(prefix, take, credit)
    }

    /** Watches the order: the initial result and up to [updates] updates, as `GET /subscribe/counter`. */
    @GetMapping("/orders/{orderId}/watch")
    suspend fun watch(
        @PathVariable orderId: String,
        @RequestParam(defaultValue = "1") updates: Int,
        @RequestParam(defaultValue = "10000") timeoutMs: Long,
    ): OrderWatch {
        requireRequest(updates >= 0) { "updates must not be negative" }
        requireRequest(timeoutMs >= 1) { "timeoutMs must be at least 1" }
        return caller.watch(id(orderId), updates, timeoutMs)
    }

    private fun id(orderId: String): String = orderId.also { requireRequest(it.isNotBlank()) { "orderId must not be blank" } }
}

/**
 * Sends the orders' own commands and queries. A command or a point query carries the order id as its routing key; this
 * instance handles them, so the library answers them in-process by default, and through a hub when it sends everything
 * through one, as in the sandbox (`EXAMPLES_THROUGH_HUB`). A stream or a subscription has no routing key.
 */
@Component
class OrderCaller(private val commands: CommandBus, private val queries: QueryBus) {
    private val log = LoggerFactory.getLogger(OrderCaller::class.java)

    /** Sends `orders.PlaceOrder`; [orderId] is made as `ord-<uuid>` when null. */
    suspend fun place(orderId: String?, customer: String, sku: String, quantity: Int): OrderStatus {
        val id = orderId ?: "ord-${UUID.randomUUID()}"
        return commands.send(PlaceOrder(id, customer, sku, quantity), routingKey = id)
    }

    /** Sends `orders.CancelOrder` with the reason `REQUESTED`. */
    suspend fun cancel(orderId: String): OrderStatus = commands.send(CancelOrder(orderId, REQUESTED, ""), routingKey = orderId)

    /** Sends `orders.GetOrder`. */
    suspend fun get(orderId: String): Order = queries.send(GetOrder(orderId), SendOptions(routingKey = orderId))

    /**
     * The order [GET /orders/{orderId}](OrdersController.get) answers: [order] with its `invoiceStatus`, `invoiceNumber` and
     * `creditNoteId` as `billing.GetInvoice` (example-e) replies them, asked for `inv-<orderId>` with the order id as routing
     * key. A reply whose status is `UNKNOWN`, and any failure of the query (no handler, no hub, a timeout, a handler that
     * failed: billing may be absent or restarted), keeps the order's locally recorded values, so the order GET keeps working.
     */
    suspend fun withInvoiceOf(order: Order): Order = try {
        val invoice = queries.send(GetInvoice("inv-${order.orderId}"), SendOptions(routingKey = order.orderId))
        if (invoice.status == Invoice.UNKNOWN) order
        else order.copy(invoiceStatus = invoice.status, invoiceNumber = invoice.number, creditNoteId = invoice.creditNoteId)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        log.debug("the invoice of {} could not be asked: {}", order.orderId, e.toString())
        order
    }

    suspend fun list(prefix: String, take: Int, credit: Int): OrderList {
        val options = StreamOptions(timeout = SharedQueriesController.STREAM_IDLE_TIMEOUT, initialCredit = credit)
        var flow = queries.stream(ListOrders(prefix), options)
        if (take > 0) flow = flow.take(take)
        val items = flow.toList()
        return OrderList(items, items.size)
    }

    /** Subscribes to the order, collects up to [updates] updates, and cancels the subscription in every case. */
    suspend fun watch(orderId: String, updates: Int, timeoutMs: Long): OrderWatch {
        val subscription = queries.subscribe(WatchOrder(orderId), SubscriptionOptions(timeout = Duration.ofMillis(timeoutMs)))
        val collected = mutableListOf<Order>()
        try {
            if (updates > 0) withTimeoutOrNull(timeoutMs) { subscription.updates.take(updates).collect { collected += it } }
        } finally {
            runCatching { subscription.cancel() } // a failing cancel must not hide the outcome of the collection
        }
        return OrderWatch(subscription.initial, collected, complete = collected.size == updates)
    }

    companion object {
        const val REQUESTED = "REQUESTED"
    }
}
