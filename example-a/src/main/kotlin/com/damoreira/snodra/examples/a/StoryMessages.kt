package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.api.Command
import com.damoreira.snodra.messaging.api.Event
import com.damoreira.snodra.messaging.api.MessageType
import com.damoreira.snodra.messaging.api.Query
import com.damoreira.snodra.messaging.api.StreamingQuery
import com.damoreira.snodra.messaging.api.SubscriptionQuery

/*
 * The order story's message types as example-a sees them (contracts/messages.md, "The story"): the orders it owns, the
 * nineteen story events every service consumes (shared schemas, copied from contracts/schemas/ as overrides), the commands
 * of the other services that its fulfilment saga sends, and the shared query examples.OrderFacts.
 *
 * The integers of the story (quantity, amount, level) are JSON integers; `at` is kept as the text it was written as.
 */

// ---- Orders, owned by example-a -------------------------------------------------------------------------------------

/** Records the order [orderId] as `PLACED` and publishes [OrderPlaced]; a known id answers its status, nothing changes. */
@MessageType("orders.PlaceOrder")
data class PlaceOrder(val orderId: String, val customer: String, val sku: String, val quantity: Int) : Command<OrderStatus>

/** Cancels a `PLACED` or `CONFIRMED` order with [reason] and [detail]; publishes [OrderCancelled]. */
@MessageType("orders.CancelOrder")
data class CancelOrder(val orderId: String, val reason: String, val detail: String) : Command<OrderStatus>

/** A `PLACED` order becomes `CONFIRMED`; publishes [OrderConfirmed]. */
@MessageType("orders.ConfirmOrder")
data class ConfirmOrder(val orderId: String) : Command<OrderStatus>

/** A `CONFIRMED` order becomes `COMPLETED`; publishes [OrderCompleted]. */
@MessageType("orders.CompleteOrder")
data class CompleteOrder(val orderId: String) : Command<OrderStatus>

/** The reply of the four orders commands: the status after the command, `UNKNOWN` for an order this instance does not know. */
data class OrderStatus(val orderId: String, val status: String)

/** The [Order] of [orderId]. */
@MessageType("orders.GetOrder")
data class GetOrder(val orderId: String) : Query<Order>

/** Streams the orders whose id starts with [prefix] (`""`: all), in the order they were placed. */
@MessageType("orders.ListOrders")
data class ListOrders(val prefix: String) : StreamingQuery<Order>

/** The [Order] of [orderId], then an update each time its status changes on this instance. */
@MessageType("orders.WatchOrder")
data class WatchOrder(val orderId: String) : SubscriptionQuery<Order, Order>

/**
 * An order as example-a keeps it; [reason] and [detail] are those of its cancellation, the flags its events' reactions, and
 * `invoiced` / [invoiceStatus] / [invoiceNumber] / [creditNoteId] what its billing events set on it.
 */
data class Order(
    val orderId: String,
    val customer: String,
    val sku: String,
    val quantity: Int,
    val amount: Long,
    val status: String,
    val reason: String,
    val detail: String,
    val dispatched: Boolean,
    val refunded: Boolean,
    val stockReleased: Boolean,
    val shipmentCancelled: Boolean,
    val invoiced: Boolean,
    val invoiceStatus: String,
    val invoiceNumber: String,
    val creditNoteId: String,
) {
    companion object {
        /** An order this instance does not know. */
        fun unknown(orderId: String) =
            Order(orderId, "", "", 0, 0, UNKNOWN, "", "", false, false, false, false, false, "", "", "")

        const val UNKNOWN = "UNKNOWN"
    }
}

// ---- The nineteen story events, which every service consumes (shared schemas) --------------------------------------

/** Published by example-a while handling [PlaceOrder], keyed by [orderId]; starts the fulfilment saga. */
@MessageType("orders.OrderPlaced")
data class OrderPlaced(val orderId: String, val customer: String, val sku: String, val quantity: Int, val amount: Long, val at: String) : Event

/** Published by example-a while handling [ConfirmOrder], keyed by [orderId]. */
@MessageType("orders.OrderConfirmed")
data class OrderConfirmed(val orderId: String, val at: String) : Event

/** Published by example-a while handling [CancelOrder], keyed by [orderId]. */
@MessageType("orders.OrderCancelled")
data class OrderCancelled(val orderId: String, val reason: String, val detail: String, val at: String) : Event

/** Published by example-a while handling [CompleteOrder], keyed by [orderId]. */
@MessageType("orders.OrderCompleted")
data class OrderCompleted(val orderId: String, val at: String) : Event

/** Published by example-b: the order's stock is reserved; [level] is the SKU's level after it. */
@MessageType("stock.StockReserved")
data class StockReserved(val orderId: String, val sku: String, val quantity: Int, val level: Int, val at: String) : Event

/** Published by example-b: the order's reservation is released. */
@MessageType("stock.StockReleased")
data class StockReleased(val orderId: String, val sku: String, val quantity: Int, val level: Int, val at: String) : Event

/** Published by example-b, keyed by [sku]: [quantity] was added. */
@MessageType("stock.StockRestocked")
data class StockRestocked(val sku: String, val quantity: Int, val level: Int, val at: String) : Event

/** Published by example-b, keyed by [sku]: the level is low, a restock is ordered. */
@MessageType("stock.StockLow")
data class StockLow(val sku: String, val level: Int, val restockId: String, val at: String) : Event

/** Published by example-c's payment saga: the gateway authorized the payment. */
@MessageType("payments.PaymentAuthorized")
data class PaymentAuthorized(val paymentId: String, val orderId: String, val amount: Long, val at: String) : Event

/** Published by example-c's payment saga: the payment is not authorized, for [reason]. */
@MessageType("payments.PaymentDeclined")
data class PaymentDeclined(val paymentId: String, val orderId: String, val reason: String, val at: String) : Event

/** Published by example-c while handling `payments.CapturePayment`. */
@MessageType("payments.PaymentCaptured")
data class PaymentCaptured(val paymentId: String, val orderId: String, val amount: Long, val at: String) : Event

/** Published by example-c while handling `payments.RefundPayment`. */
@MessageType("payments.PaymentRefunded")
data class PaymentRefunded(val paymentId: String, val orderId: String, val amount: Long, val at: String) : Event

/** Published by example-d while handling `shipping.CreateShipment`. */
@MessageType("shipping.ShipmentCreated")
data class ShipmentCreated(val shipmentId: String, val orderId: String, val customer: String, val at: String) : Event

/** Published by example-d's shipment saga: the carrier's label is ready. */
@MessageType("shipping.ShipmentDispatched")
data class ShipmentDispatched(val shipmentId: String, val orderId: String, val at: String) : Event

/** Published by example-d while handling `shipping.MarkDelivered`. */
@MessageType("shipping.ShipmentDelivered")
data class ShipmentDelivered(val shipmentId: String, val orderId: String, val at: String) : Event

/** Published by example-d: the shipment is cancelled, for [reason]. */
@MessageType("shipping.ShipmentCancelled")
data class ShipmentCancelled(val shipmentId: String, val orderId: String, val reason: String, val at: String) : Event

/** Published by example-e: the palindrome check of [word] ([palindrome]) is done. */
@MessageType("examples.PalindromeChecked")
data class PalindromeChecked(val word: String, val palindrome: Boolean, val at: String) : Event

/** Published by `billing.Invoicing` (example-e) when the invoicing authority answered, keyed by [orderId]; [number] is `INV-<orderId>`. */
@MessageType("billing.InvoiceIssued")
data class InvoiceIssued(
    val invoiceId: String,
    val orderId: String,
    val customer: String,
    val sku: String,
    val amount: Long,
    val number: String,
    val at: String,
) : Event

/** Published by example-e while voiding an invoice, keyed by [orderId]. */
@MessageType("billing.InvoiceVoided")
data class InvoiceVoided(val invoiceId: String, val orderId: String, val reason: String, val at: String) : Event

/** Published by example-e while crediting an invoice, keyed by [orderId]; [creditNoteId] is `cn-<orderId>`. */
@MessageType("billing.CreditNoteIssued")
data class CreditNoteIssued(
    val creditNoteId: String,
    val invoiceId: String,
    val orderId: String,
    val amount: Long,
    val reason: String,
    val at: String,
) : Event

// ---- The invoice of an order, asked of example-e (contracts/messages.md, "Billing (example-e)") ---------------------

/**
 * Sent for `GET /orders/{orderId}` through the hub: `billing.GetInvoice{invoiceId: inv-<orderId>}`, the order id as its
 * routing key. example-a sends it by class and declares nothing for it: the owner is example-e.
 */
@MessageType("billing.GetInvoice")
data class GetInvoice(val invoiceId: String) : Query<Invoice>

/**
 * The reply of [GetInvoice]: an invoice as example-e keeps it ([amount] an integer, every other field a string, [at] the
 * time of its last status change). An invoice the answering instance does not know has [status] `UNKNOWN` and its
 * strings empty.
 */
data class Invoice(
    val invoiceId: String,
    val orderId: String,
    val paymentId: String,
    val customer: String,
    val sku: String,
    val amount: Long,
    val status: String,
    val number: String,
    val reason: String,
    val creditNoteId: String,
    val at: String,
) {
    companion object {
        const val UNKNOWN = "UNKNOWN"
    }
}

// ---- The other services' commands, sent by the fulfilment saga ------------------------------------------------------
// Declared by their owners only: example-a sends them by wire name and declares nothing; the saga reads no reply.

/** example-b: reserve [quantity] of [sku] for the order. */
@MessageType("stock.ReserveStock")
data class ReserveStock(val orderId: String, val sku: String, val quantity: Int) : Command<JsonReply>

/** example-b: release the order's reservation. */
@MessageType("stock.ReleaseStock")
data class ReleaseStock(val orderId: String) : Command<JsonReply>

/** example-c: record the payment and ask the gateway. */
@MessageType("payments.AuthorizePayment")
data class AuthorizePayment(val paymentId: String, val orderId: String, val customer: String, val amount: Long) : Command<JsonReply>

/** example-c: capture an authorized payment. */
@MessageType("payments.CapturePayment")
data class CapturePayment(val paymentId: String) : Command<JsonReply>

/** example-c: refund the payment. */
@MessageType("payments.RefundPayment")
data class RefundPayment(val paymentId: String) : Command<JsonReply>

/** example-d: record the shipment and ask the carrier. */
@MessageType("shipping.CreateShipment")
data class CreateShipment(val shipmentId: String, val orderId: String, val customer: String, val sku: String, val quantity: Int) :
    Command<JsonReply>

/** example-d: cancel the shipment. */
@MessageType("shipping.CancelShipment")
data class CancelShipment(val shipmentId: String) : Command<JsonReply>

// ---- The order facts (shared schemas) -------------------------------------------------------------------------------

/** Shared query: what the answering instance knows of the order [orderId]. */
@MessageType("examples.OrderFacts")
data class OrderFacts(val orderId: String) : Query<OrderFactsAnswer>

/** Reply to [OrderFacts]: the answering service's view of the order ([status]) and the story events it published for it. */
data class OrderFactsAnswer(val service: String, val instance: String, val orderId: String, val status: String, val facts: List<Fact>)

/** A story event published for an order: its wire [type] and its `at`. */
data class Fact(val type: String, val at: String)
