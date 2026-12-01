package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.saga.SagaCommandFailed.Reason
import com.damoreira.snodra.messaging.test.SagaTestFixture
import java.time.Duration
import java.time.Instant
import kotlin.test.Test

class FulfilmentSagaTest {
    private val t0 = Instant.parse("2026-11-30T10:00:00Z")
    private val at = t0.toString()

    private fun saga() = SagaTestFixture(FulfilmentSaga::class).givenCurrentTime(t0)

    private val placed = OrderPlaced("o1", "ada", "widget", 2, 20, at)
    private val reserved = StockReserved("o1", "widget", 2, 98, at)
    private val authorized = PaymentAuthorized("pay-o1", "o1", 20, at)
    private val created = ShipmentCreated("ship-o1", "o1", "ada", at)
    private val captured = PaymentCaptured("pay-o1", "o1", 20, at)
    private val delivered = ShipmentDelivered("ship-o1", "o1", at)

    @Test
    fun `an order reserves stock and gets 20 seconds to be paid`() {
        saga().whenEvent(placed)
            .expectActiveSagas(1)
            .expectAssociation("orderId", "o1")
            .expectDispatchedCommands(ReserveStock("o1", "widget", 2))
            .expectScheduledDeadline("payment-deadline", t0.plusSeconds(20))
    }

    @Test
    fun `reserved stock asks for the payment`() {
        saga().givenEvents(placed)
            .whenEvent(reserved)
            .expectDispatchedCommands(AuthorizePayment("pay-o1", "o1", "ada", 20))
            .expectActiveSagas(1)
    }

    @Test
    fun `an authorized payment cancels the deadline and creates the shipment`() {
        saga().givenEvents(placed, reserved)
            .whenEvent(authorized)
            .expectDispatchedCommands(CreateShipment("ship-o1", "o1", "ada", "widget", 2))
            .expectNoScheduledDeadlines()
            .whenTimeElapses(Duration.ofSeconds(30))
            .expectDispatchedCommands(CreateShipment("ship-o1", "o1", "ada", "widget", 2))
    }

    @Test
    fun `a created shipment captures the payment`() {
        saga().givenEvents(placed, reserved, authorized)
            .whenEvent(created)
            .expectDispatchedCommands(CapturePayment("pay-o1"))
    }

    @Test
    fun `a captured payment confirms the order`() {
        saga().givenEvents(placed, reserved, authorized, created)
            .whenEvent(captured)
            .expectDispatchedCommands(ConfirmOrder("o1"))
            .expectActiveSagas(1)
    }

    @Test
    fun `a shipment delivered after the capture completes the order and ends the saga`() {
        saga().givenEvents(placed, reserved, authorized, created, captured)
            .whenEvent(delivered)
            .expectDispatchedCommands(CompleteOrder("o1"))
            .expectSagaEnded()
            .expectNoScheduledDeadlines()
    }

    @Test
    fun `a capture after the delivery confirms and completes the order and ends the saga`() {
        saga().givenEvents(placed, reserved, authorized, created)
            .whenEvent(delivered)
            .expectDispatchedCommands()
            .expectActiveSagas(1)
            .whenEvent(captured)
            .expectDispatchedCommands(ConfirmOrder("o1"), CompleteOrder("o1"))
            .expectSagaEnded()
            .expectNoScheduledDeadlines()
    }

    @Test
    fun `a capture that fails after the delivery cancels the order`() {
        saga().givenEvents(placed, reserved, authorized, created, delivered)
            .whenCommandFailed(CapturePayment("pay-o1"), Reason.EXHAUSTED)
            .expectDispatchedCommands(CancelOrder("o1", "STEP_FAILED", "payments.CapturePayment: EXHAUSTED"))
            .expectActiveSagas(1)
            .whenEvent(OrderCancelled("o1", "STEP_FAILED", "payments.CapturePayment: EXHAUSTED", at))
            .expectDispatchedCommands(
                CancelOrder("o1", "STEP_FAILED", "payments.CapturePayment: EXHAUSTED"),
                CancelShipment("ship-o1"),
                RefundPayment("pay-o1"),
                ReleaseStock("o1"),
            )
            .expectSagaEnded()
    }

    @Test
    fun `an event of another order leaves the saga alone`() {
        saga().givenEvents(placed)
            .whenEvent(StockReserved("o2", "widget", 2, 98, at))
            .expectDispatchedCommands()
            .expectActiveSagas(1)
    }

    @Test
    fun `a declined payment cancels the order`() {
        saga().givenEvents(placed, reserved)
            .whenEvent(PaymentDeclined("pay-o1", "o1", "DECLINED", at))
            .expectDispatchedCommands(CancelOrder("o1", "PAYMENT_DECLINED", "DECLINED"))
            .expectActiveSagas(1)
    }

    @Test
    fun `an order not paid in 20 seconds is cancelled`() {
        saga().givenEvents(placed, reserved)
            .whenTimeElapses(Duration.ofSeconds(19))
            .expectDispatchedCommands()
            .whenTimeElapses(Duration.ofSeconds(1))
            .expectDispatchedCommands(CancelOrder("o1", "PAYMENT_TIMEOUT", ""))
            .expectActiveSagas(1)
    }

    @Test
    fun `a cancelled shipment cancels the order`() {
        saga().givenEvents(placed, reserved, authorized, created)
            .whenEvent(ShipmentCancelled("ship-o1", "o1", "TIMEOUT", at))
            .expectDispatchedCommands(CancelOrder("o1", "SHIPMENT_CANCELLED", "TIMEOUT"))
    }

    @Test
    fun `a failed reservation is out of stock`() {
        saga().givenEvents(placed)
            .whenCommandFailed(ReserveStock("o1", "widget", 2), Reason.FAILED, "out of stock")
            .expectDispatchedCommands(CancelOrder("o1", "OUT_OF_STOCK", "stock.ReserveStock: FAILED"))
    }

    @Test
    fun `a reservation given up for another reason is a failed step`() {
        saga().givenEvents(placed)
            .whenCommandFailed(ReserveStock("o1", "widget", 2), Reason.EXHAUSTED)
            .expectDispatchedCommands(CancelOrder("o1", "STEP_FAILED", "stock.ReserveStock: EXHAUSTED"))
    }

    @Test
    fun `a step nobody handles is a failed step`() {
        saga().givenEvents(placed, reserved)
            .whenCommandFailed(AuthorizePayment("pay-o1", "o1", "ada", 20), Reason.EXHAUSTED, "no handler, retried")
            .expectDispatchedCommands(CancelOrder("o1", "STEP_FAILED", "payments.AuthorizePayment: EXHAUSTED"))
    }

    @Test
    fun `a step refused for want of a handler without a hub is a failed step`() {
        saga().givenEvents(placed, reserved)
            .whenCommandFailed(AuthorizePayment("pay-o1", "o1", "ada", 20), Reason.NO_HANDLER)
            .expectDispatchedCommands(CancelOrder("o1", "STEP_FAILED", "payments.AuthorizePayment: NO_HANDLER"))
    }

    @Test
    fun `a refused capture is a failed step`() {
        saga().givenEvents(placed, reserved, authorized, created)
            .whenCommandFailed(CapturePayment("pay-o1"), Reason.FAILED)
            .expectDispatchedCommands(CancelOrder("o1", "STEP_FAILED", "payments.CapturePayment: FAILED"))
    }

    @Test
    fun `a failure of an orders command changes nothing`() {
        saga().givenEvents(placed, reserved, authorized, created, captured)
            .whenCommandFailed(ConfirmOrder("o1"), Reason.FAILED)
            .expectDispatchedCommands()
            .expectActiveSagas(1)
    }

    @Test
    fun `a cancelled order compensates in reverse and ends`() {
        saga().givenEvents(placed, reserved, authorized, created)
            .whenEvent(OrderCancelled("o1", "STEP_FAILED", "payments.CapturePayment: FAILED", at))
            .expectDispatchedCommands(CancelShipment("ship-o1"), RefundPayment("pay-o1"), ReleaseStock("o1"))
            .expectSagaEnded()
            .expectNoScheduledDeadlines()
    }

    @Test
    fun `an order cancelled before anything was done only releases`() {
        saga().givenEvents(placed)
            .whenEvent(OrderCancelled("o1", "OUT_OF_STOCK", "stock.ReserveStock: FAILED", at))
            .expectDispatchedCommands(ReleaseStock("o1"))
            .expectSagaEnded()
            .expectNoScheduledDeadlines()
    }

    @Test
    fun `an order cancelled while its payment was requested refunds and releases`() {
        saga().givenEvents(placed, reserved)
            .whenEvent(OrderCancelled("o1", "REQUESTED", "", at))
            .expectDispatchedCommands(RefundPayment("pay-o1"), ReleaseStock("o1"))
            .expectSagaEnded()
    }

    @Test
    fun `a failure or an event after the saga ended is ignored`() {
        saga().givenEvents(placed, reserved, authorized, created, OrderCancelled("o1", "STEP_FAILED", "x", at))
            .whenCommandFailed(CancelShipment("ship-o1"), Reason.FAILED)
            .whenCommandFailed(RefundPayment("pay-o1"), Reason.EXHAUSTED)
            .whenEvent(PaymentDeclined("pay-o1", "o1", "TIMEOUT", at))
            .whenTimeElapses(Duration.ofSeconds(60))
            .expectDispatchedCommands()
    }
}
