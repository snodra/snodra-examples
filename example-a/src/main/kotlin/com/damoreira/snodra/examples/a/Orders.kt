package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.EventBus
import com.damoreira.snodra.messaging.QueryUpdateEmitter
import com.damoreira.snodra.messaging.api.Event
import com.damoreira.snodra.messaging.emit
import com.damoreira.snodra.messaging.external.RetryableExternalException
import com.damoreira.snodra.messaging.handler.CommandHandler
import com.damoreira.snodra.messaging.handler.QueryHandler
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.asFlow
import org.springframework.stereotype.Component
import java.time.Instant

/**
 * The orders example-a owns in the order story (contracts/messages.md, "Orders (example-a)"): this instance's orders in
 * memory, in the order they were placed, the handlers of the four commands and the three queries, the flags and invoice fields the plain event
 * handlers set ([StoryEvents]) and the facts of each order for `examples.OrderFacts`.
 *
 * A command changes the state under the lock and publishes outside it: the outbox append is a database write, not part of
 * any transaction with this memory. When the publish fails the change is taken back (the fact recorded for the event always
 * goes; the status is restored only while it is still the one the command set), so the command fails as a whole: a caller
 * that sends it again finds the state it found and publishes then. It fails with the library's retryable marker
 * ([RetryableExternalException]): the fulfilment saga's relay, which sent it, sends it again; an HTTP caller gets the
 * handler error. Every status change is emitted under the lock to the [WatchOrder] subscriptions, so they see the
 * changes in order; a change of a flag alone emits nothing.
 */
@Component
class Orders(private val events: EventBus, private val emitter: QueryUpdateEmitter) {
    private val lock = Any()
    private val orders = LinkedHashMap<String, Order>() // guarded by lock; insertion order is the order placed
    private val history = HashMap<String, MutableList<Fact>>() // guarded by lock; by orderId, oldest first

    /** The flags the plain event handlers set on an order. */
    enum class Flag { DISPATCHED, REFUNDED, STOCK_RELEASED, SHIPMENT_CANCELLED }

    @CommandHandler
    suspend fun place(cmd: PlaceOrder): OrderStatus {
        val id = cmd.orderId
        val event = synchronized(lock) {
            orders[id]?.let { return OrderStatus(id, it.status) }
            val amount = cmd.quantity.toLong() * UNIT_PRICE
            val order = Order(id, cmd.customer, cmd.sku, cmd.quantity, amount, PLACED, "", "", false, false, false, false, false, "", "", "")
            orders[id] = order
            val event = OrderPlaced(id, cmd.customer, cmd.sku, cmd.quantity, amount, now())
            addFact(id, ORDER_PLACED, event.at)
            emitChange(order)
            event
        }
        publishOrUndo(event, id) {
            removeFact(id, ORDER_PLACED, event.at)
            if (orders[id]?.status == PLACED) {
                orders.remove(id)
                emitChange(Order.unknown(id))
            }
        }
        return OrderStatus(id, PLACED)
    }

    @CommandHandler
    suspend fun cancel(cmd: CancelOrder): OrderStatus =
        transition(cmd.orderId, setOf(PLACED, CONFIRMED), ORDER_CANCELLED, { it.copy(status = CANCELLED, reason = cmd.reason, detail = cmd.detail) }) { at ->
            OrderCancelled(cmd.orderId, cmd.reason, cmd.detail, at)
        }

    @CommandHandler
    suspend fun confirm(cmd: ConfirmOrder): OrderStatus =
        transition(cmd.orderId, setOf(PLACED), ORDER_CONFIRMED, { it.copy(status = CONFIRMED) }) { at -> OrderConfirmed(cmd.orderId, at) }

    @CommandHandler
    suspend fun complete(cmd: CompleteOrder): OrderStatus =
        transition(cmd.orderId, setOf(CONFIRMED), ORDER_COMPLETED, { it.copy(status = COMPLETED) }) { at -> OrderCompleted(cmd.orderId, at) }

    @QueryHandler
    fun get(q: GetOrder): Order = of(q.orderId)

    @QueryHandler
    fun list(q: ListOrders): Flow<Order> = synchronized(lock) { orders.values.filter { it.orderId.startsWith(q.prefix) } }.asFlow()

    /** The initial result of a watch; its updates are emitted by every status change ([emitChange]). */
    @QueryHandler
    fun watch(q: WatchOrder): Order = of(q.orderId)

    /** The order [orderId], or [Order.unknown]. */
    fun of(orderId: String): Order = synchronized(lock) { orders[orderId] } ?: Order.unknown(orderId)

    /** The status of [orderId] (`UNKNOWN` when unknown) and the facts of the events published for it, oldest first. */
    fun facts(orderId: String): Pair<String, List<Fact>> = synchronized(lock) {
        (orders[orderId]?.status ?: Order.UNKNOWN) to history[orderId].orEmpty().toList()
    }

    /** Sets [flag] on the order [orderId]; an order this instance does not know is left alone. No update is emitted. */
    fun flag(orderId: String, flag: Flag) {
        synchronized(lock) {
            val order = orders[orderId] ?: return
            orders[orderId] = when (flag) {
                Flag.DISPATCHED -> order.copy(dispatched = true)
                Flag.REFUNDED -> order.copy(refunded = true)
                Flag.STOCK_RELEASED -> order.copy(stockReleased = true)
                Flag.SHIPMENT_CANCELLED -> order.copy(shipmentCancelled = true)
            }
        }
    }

    /**
     * Sets the order [orderId]'s invoice fields; `null` leaves a field as it was, `invoiced` starts `false`. An order this
     * instance does not know is left alone, as [flag] leaves it. No update is emitted.
     */
    fun invoice(orderId: String, invoiced: Boolean?, invoiceStatus: String, invoiceNumber: String?, creditNoteId: String?) {
        synchronized(lock) {
            val order = orders[orderId] ?: return
            orders[orderId] = order.copy(
                invoiced = invoiced ?: order.invoiced,
                invoiceStatus = invoiceStatus,
                invoiceNumber = invoiceNumber ?: order.invoiceNumber,
                creditNoteId = creditNoteId ?: order.creditNoteId,
            )
        }
    }

    /**
     * Moves the order [orderId] from one of the statuses [from] with [change] and publishes the event [eventOf] makes (wire
     * name [type]). An unknown order answers `UNKNOWN`; an order in another status is unchanged and nothing is published.
     */
    private suspend fun transition(
        orderId: String,
        from: Set<String>,
        type: String,
        change: (Order) -> Order,
        eventOf: (String) -> Event,
    ): OrderStatus {
        val (at, before, after) = synchronized(lock) {
            val at = now() // under the lock, so the facts are stored oldest first
            val order = orders[orderId] ?: return OrderStatus(orderId, Order.UNKNOWN)
            if (order.status !in from) return OrderStatus(orderId, order.status)
            val changed = change(order)
            orders[orderId] = changed
            addFact(orderId, type, at)
            emitChange(changed)
            Triple(at, order, changed)
        }
        publishOrUndo(eventOf(at), orderId) {
            removeFact(orderId, type, at)
            val current = orders[orderId]
            if (current != null && current.status == after.status) {
                val restored = current.copy(status = before.status, reason = before.reason, detail = before.detail)
                orders[orderId] = restored
                emitChange(restored)
            }
        }
        return OrderStatus(orderId, after.status)
    }

    /**
     * Publishes [event] keyed by [orderId]; when that fails, runs [undo] under the lock and fails with the retryable marker,
     * so a saga's relay sends the command again.
     */
    private suspend fun publishOrUndo(event: Event, orderId: String, undo: () -> Unit) {
        try {
            events.publish(event, key = orderId)
        } catch (e: CancellationException) {
            synchronized(lock) { undo() }
            throw e
        } catch (e: Exception) {
            synchronized(lock) { undo() }
            throw RetryableExternalException("${event::class.simpleName} of $orderId could not be published: ${e.message}", e)
        }
    }

    private fun addFact(orderId: String, type: String, at: String) {
        history.getOrPut(orderId) { mutableListOf() } += Fact(type, at)
    }

    private fun removeFact(orderId: String, type: String, at: String) {
        val facts = history[orderId] ?: return
        val i = facts.indexOfLast { it.type == type && it.at == at }
        if (i >= 0) facts.removeAt(i)
        if (facts.isEmpty()) history.remove(orderId)
    }

    private fun emitChange(order: Order) {
        emitter.emit<WatchOrder, Order>({ it.orderId == order.orderId }, order)
    }

    private fun now(): String = Instant.now().toString()

    companion object {
        /** An order's amount is its quantity times this. */
        const val UNIT_PRICE = 10L

        const val PLACED = "PLACED"
        const val CONFIRMED = "CONFIRMED"
        const val COMPLETED = "COMPLETED"
        const val CANCELLED = "CANCELLED"

        /** The order's `invoiceStatus` after a billing event's reaction. */
        const val ISSUED = "ISSUED"
        const val VOIDED = "VOIDED"
        const val CREDITED = "CREDITED"

        const val ORDER_PLACED = "orders.OrderPlaced"
        const val ORDER_CONFIRMED = "orders.OrderConfirmed"
        const val ORDER_CANCELLED = "orders.OrderCancelled"
        const val ORDER_COMPLETED = "orders.OrderCompleted"
    }
}
