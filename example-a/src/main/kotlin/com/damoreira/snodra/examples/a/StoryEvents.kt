package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.MessageContext
import com.damoreira.snodra.messaging.handler.EventHandler
import org.springframework.stereotype.Component

/**
 * The plain event handlers of the order story (contracts/messages.md, "Plain event handlers"): one per story event in the
 * `default` processor, beside the fulfilment saga. Each records the event for `GET /events/seen` ([EventsSeen]), then
 * applies example-a's reaction, if it has one: a dispatched shipment, a refunded payment, released stock and a cancelled
 * shipment set the order's flag ([Orders.flag]); the billing events set the order's invoice fields ([Orders.invoice]);
 * an order this instance does not know is left alone.
 */
@Component
class StoryEvents(private val seen: EventsSeen, private val orders: Orders) {
    @EventHandler
    fun on(e: OrderPlaced, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: OrderConfirmed, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: OrderCancelled, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: OrderCompleted, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: StockReserved, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: StockReleased, ctx: MessageContext) {
        seen.add(ctx, e)
        orders.flag(e.orderId, Orders.Flag.STOCK_RELEASED)
    }

    @EventHandler
    fun on(e: StockRestocked, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: StockLow, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: PaymentAuthorized, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: PaymentDeclined, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: PaymentCaptured, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: PaymentRefunded, ctx: MessageContext) {
        seen.add(ctx, e)
        orders.flag(e.orderId, Orders.Flag.REFUNDED)
    }

    @EventHandler
    fun on(e: ShipmentCreated, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: ShipmentDispatched, ctx: MessageContext) {
        seen.add(ctx, e)
        orders.flag(e.orderId, Orders.Flag.DISPATCHED)
    }

    @EventHandler
    fun on(e: ShipmentDelivered, ctx: MessageContext) = seen.add(ctx, e)

    @EventHandler
    fun on(e: ShipmentCancelled, ctx: MessageContext) {
        seen.add(ctx, e)
        orders.flag(e.orderId, Orders.Flag.SHIPMENT_CANCELLED)
    }

    @EventHandler
    fun on(e: InvoiceIssued, ctx: MessageContext) {
        seen.add(ctx, e)
        orders.invoice(
            e.orderId,
            invoiced = true,
            invoiceStatus = Orders.ISSUED,
            invoiceNumber = e.number,
            creditNoteId = null,
        )
    }

    @EventHandler
    fun on(e: InvoiceVoided, ctx: MessageContext) {
        seen.add(ctx, e)
        orders.invoice(e.orderId, invoiced = null, invoiceStatus = Orders.VOIDED, invoiceNumber = null, creditNoteId = null)
    }

    @EventHandler
    fun on(e: CreditNoteIssued, ctx: MessageContext) {
        seen.add(ctx, e)
        orders.invoice(
            e.orderId,
            invoiced = null,
            invoiceStatus = Orders.CREDITED,
            invoiceNumber = null,
            creditNoteId = e.creditNoteId,
        )
    }
}
