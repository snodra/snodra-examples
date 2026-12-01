package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.api.Command
import com.damoreira.snodra.messaging.saga.DeadlineHandler
import com.damoreira.snodra.messaging.saga.DeadlineManager
import com.damoreira.snodra.messaging.saga.EndSaga
import com.damoreira.snodra.messaging.saga.Saga
import com.damoreira.snodra.messaging.saga.SagaCommandFailed
import com.damoreira.snodra.messaging.saga.SagaCommands
import com.damoreira.snodra.messaging.saga.SagaEventHandler
import com.damoreira.snodra.messaging.saga.SagaLifecycle
import com.damoreira.snodra.messaging.saga.StartSaga
import java.time.Duration

/**
 * `orders.Fulfilment` (contracts/messages.md, "The story's sagas"): takes an order through stock (example-b), payment
 * (example-c) and shipping (example-d), and compensates when a step fails.
 *
 * It starts on [OrderPlaced] and is associated by `orderId`, which every event of the order carries; every command it sends
 * carries `orderId` as routing key. Reserve the stock, then ask for the payment within [PAYMENT_DEADLINE]; an authorized
 * payment creates the shipment, a created shipment captures the payment and a captured payment confirms the order. The
 * captured payment and the delivered shipment come in either order: whichever comes second sends `orders.CompleteOrder`
 * and ends the saga, so a capture that fails after the delivery still finds the saga and cancels the order. A declined
 * payment, the deadline, a cancelled shipment or a command that failed for good ([SagaCommandFailed], `detail`
 * `<commandType>: <REASON>` with the reason the library gives) sends `orders.CancelOrder`; the
 * resulting [OrderCancelled], whoever asked for it, undoes in reverse what was done (the shipment, the payment, always the
 * stock) and ends the saga. Once cancelling, nothing sends `orders.CancelOrder` again.
 *
 * A command whose owner is not running is retried by the library's relay and holds back the commands the saga records after
 * it, which go out in the order recorded once it went through or was given up (`EXHAUSTED`, after the relay's settings'
 * attempts); the `orders.CancelOrder` sent first wins. A reservation or payment request still held when the deadline falls
 * due is therefore followed by the deadline's cancel: the order ends `PAYMENT_TIMEOUT` whether the owner came back or not.
 * Only a step held after the payment was authorized ends `STEP_FAILED` with `<commandType>: EXHAUSTED` (or goes on, when its
 * owner is back in time).
 */
@Saga(name = "orders.Fulfilment")
class FulfilmentSaga {
    var orderId: String = ""
    var customer: String = ""
    var sku: String = ""
    var quantity: Int = 0
    var amount: Long = 0
    var paymentRequested = false
    var shipmentRequested = false
    var captured = false
    var delivered = false
    var cancelling = false

    @StartSaga
    @SagaEventHandler(associationProperty = "orderId")
    fun on(e: OrderPlaced, commands: SagaCommands, deadlines: DeadlineManager) {
        orderId = e.orderId
        customer = e.customer
        sku = e.sku
        quantity = e.quantity
        amount = e.amount
        send(commands, ReserveStock(orderId, sku, quantity))
        deadlines.schedule(PAYMENT_DEADLINE, PAYMENT_DEADLINE_NAME)
    }

    @SagaEventHandler(associationProperty = "orderId")
    fun on(e: StockReserved, commands: SagaCommands) {
        send(commands, AuthorizePayment(paymentId(), orderId, customer, amount))
        paymentRequested = true
    }

    @SagaEventHandler(associationProperty = "orderId")
    fun on(e: PaymentAuthorized, commands: SagaCommands, deadlines: DeadlineManager) {
        deadlines.cancelAll(PAYMENT_DEADLINE_NAME)
        send(commands, CreateShipment(shipmentId(), orderId, customer, sku, quantity))
        shipmentRequested = true
    }

    @SagaEventHandler(associationProperty = "orderId")
    fun on(e: ShipmentCreated, commands: SagaCommands) = send(commands, CapturePayment(paymentId()))

    @SagaEventHandler(associationProperty = "orderId")
    fun on(e: PaymentCaptured, saga: SagaLifecycle, commands: SagaCommands) {
        captured = true
        send(commands, ConfirmOrder(orderId))
        if (delivered) complete(saga, commands)
    }

    @SagaEventHandler(associationProperty = "orderId")
    fun on(e: ShipmentDelivered, saga: SagaLifecycle, commands: SagaCommands) {
        delivered = true
        if (captured) complete(saga, commands)
    }

    @SagaEventHandler(associationProperty = "orderId")
    fun on(e: PaymentDeclined, commands: SagaCommands) = cancel(commands, PAYMENT_DECLINED, e.reason)

    @DeadlineHandler(PAYMENT_DEADLINE_NAME)
    fun paymentDeadline(commands: SagaCommands) = cancel(commands, PAYMENT_TIMEOUT, "")

    @SagaEventHandler(associationProperty = "orderId")
    fun on(e: ShipmentCancelled, commands: SagaCommands) = cancel(commands, SHIPMENT_CANCELLED, e.reason)

    /** Delivered to this saga by its id. A failed `orders.*` command (the saga's own service) changes nothing. */
    @SagaEventHandler(associationProperty = "sagaId")
    fun on(e: SagaCommandFailed, commands: SagaCommands) {
        if (e.commandType.startsWith(ORDERS_PREFIX)) return
        val outOfStock = e.commandType == RESERVE_STOCK && e.reason == SagaCommandFailed.Reason.FAILED
        cancel(commands, if (outOfStock) OUT_OF_STOCK else STEP_FAILED, "${e.commandType}: ${e.reason.name}")
    }

    @EndSaga
    @SagaEventHandler(associationProperty = "orderId")
    fun on(e: OrderCancelled, commands: SagaCommands) {
        cancelling = true
        if (shipmentRequested) send(commands, CancelShipment(shipmentId()))
        if (paymentRequested) send(commands, RefundPayment(paymentId()))
        send(commands, ReleaseStock(orderId))
    }

    /** Both the capture and the delivery are in: the order is complete and the saga ends. */
    private fun complete(saga: SagaLifecycle, commands: SagaCommands) {
        send(commands, CompleteOrder(orderId))
        saga.end()
    }

    private fun cancel(commands: SagaCommands, reason: String, detail: String) {
        if (!cancelling) send(commands, CancelOrder(orderId, reason, detail))
    }

    private fun send(commands: SagaCommands, command: Command<*>) = commands.send(command, routingKey = orderId)

    private fun paymentId() = "pay-$orderId"

    private fun shipmentId() = "ship-$orderId"

    companion object {
        /** From [OrderPlaced] to [PaymentAuthorized]. */
        val PAYMENT_DEADLINE: Duration = Duration.ofSeconds(20)
        const val PAYMENT_DEADLINE_NAME = "payment-deadline"

        const val ORDERS_PREFIX = "orders."
        const val RESERVE_STOCK = "stock.ReserveStock"

        const val OUT_OF_STOCK = "OUT_OF_STOCK"
        const val PAYMENT_DECLINED = "PAYMENT_DECLINED"
        const val PAYMENT_TIMEOUT = "PAYMENT_TIMEOUT"
        const val SHIPMENT_CANCELLED = "SHIPMENT_CANCELLED"
        const val STEP_FAILED = "STEP_FAILED"
    }
}
