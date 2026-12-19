"""The shipment saga ``shipping.Shipment`` (contracts/messages.md, "The story's sagas"): the partner, as carrier,
makes the shipment's label, and the shipment waits for the order's invoice before it is delivered.

It starts on ``shipping.ShipmentCreated``, associated by ``shipmentId`` (the order by ``orderId`` as well, its
secondary association, from the start). It sends ``shipping.RequestLabel`` (the job
``{jobId: shipmentId, name: customer}``, with this service's reply webhook and reply topic, contracts/partner.md),
gives the carrier 30 seconds (``label-timeout``), and polls the job every 2 seconds (``shipping.PollCarrier``, attempt
1, 2, …) for a ``poll-`` customer only: the poll handler publishes ``shipping.LabelReady`` once the job is done, and a
``webhook-``, ``topic-`` or unprefixed customer's answer arrives as ``LabelReady`` by the webhook or the reply topic.
Then:

- ``LabelReady``: cancels ``label-timeout`` and the polling and publishes ``shipping.ShipmentDispatched``; when the
  order is invoiced already, it schedules ``deliver`` in 3 seconds (``DELIVERY_TIME``), otherwise the deadline
  ``invoice-timeout`` in 15 seconds (``INVOICE_DEADLINE``);
- ``billing.InvoiceIssued`` (by ``orderId``): the order is invoiced; when the shipment is dispatched and its delivery
  is not scheduled yet, it cancels ``invoice-timeout`` and schedules ``deliver`` in ``DELIVERY_TIME``;
- ``invoice-timeout``: the shipment, dispatched and never invoiced, is settled ``CANCELLED`` with ``reason``
  ``NOT_INVOICED`` and ``shipping.ShipmentCancelled{NOT_INVOICED}`` is published; ends. Delivered or cancelled
  meanwhile, it ends without publishing;
- ``deliver``: sends ``shipping.MarkDelivered``; ``shipping.ShipmentDelivered`` ends the shipment;
- ``label-timeout``: ``shipping.ShipmentCancelled{TIMEOUT}``; ends;
- a command given up for good (``SagaCommandFailed``): ``ShipmentCancelled{the failure's name}`` (``UNKNOWN_OUTCOME``
  for a ``crash-`` job); ends. Once the shipment is dispatched, a failed ``shipping.PollCarrier`` (a poll sent before
  the label was ready) changes nothing: the outcome is known;
- ``shipping.ShipmentCancelled`` (a cancel on request, or its own): ends.

The outcome is set in this instance's memory before the event is recorded (:meth:`Shipments.settle`), so a command
that follows the event never meets the old status. A shipment ``CANCELLED`` on request or ``DELIVERED`` is never
overwritten and the event is then not published; nor is it for a shipment this instance does not know (lost on
restart). The library runs two handlings of one saga instance (an event and a deadline) side by side and keeps the
one that commits first: an outcome that meets another outcome of the same saga not committed yet fails its handling
(:class:`OutcomeRace`). The library attempts an event's handling twice in quick succession (a deadline's is left for
its next claim), and by then finds the saga as the first one left it; an event's handling that loses both attempts is
parked as a saga failure, and nothing is published for it. A handler only records: no I/O. Every command and event
of a shipment carries the order as routing key, except ``LabelReady`` (keyed by ``shipmentId``).
"""

import logging

import snodra

from example_d.shipments import CANCELLED, CREATED, DISPATCHED, Shipments
from example_d.story_messages import (
    InvoiceIssued,
    LabelReady,
    MarkDelivered,
    PollCarrier,
    RequestLabel,
    ShipmentCancelled,
    ShipmentCreated,
    ShipmentDelivered,
    ShipmentDispatched,
)

log = logging.getLogger("example_d.shipment_saga")

SHIPMENT_SAGA = "shipping.Shipment"
"""The saga's name."""
ASSOCIATION = "shipmentId"
"""The saga's association key: the shipment's id."""
ORDER_ASSOCIATION = "orderId"
"""The saga's secondary association key: the order's id, from the start."""
PARTNER_TIMEOUT = 30.0
"""What the carrier has from the saga's start, in seconds (PARTNER_TIMEOUT)."""
POLL_EVERY = 2.0
"""How often the saga polls the carrier, in seconds (POLL_EVERY)."""
DELIVERY_TIME = 3.0
"""From the dispatch to ``shipping.MarkDelivered``, once the order is invoiced, in seconds (DELIVERY_TIME)."""
INVOICE_DEADLINE = 15.0
"""What the shipment waits for ``billing.InvoiceIssued`` after its dispatch, in seconds (INVOICE_DEADLINE)."""
LABEL_TIMEOUT = "label-timeout"
POLL_CARRIER = "poll-carrier"
DELIVER = "deliver"
INVOICE_TIMEOUT = "invoice-timeout"
REASON_TIMEOUT = "TIMEOUT"
REASON_NOT_INVOICED = "NOT_INVOICED"
POLL_PREFIX = "poll-"
"""The customer prefix of a job the saga polls (contracts/partner.md, "How the partner answers")."""
POLL_CARRIER_TYPE = "shipping.PollCarrier"
"""The wire name of the poll command, as a ``SagaCommandFailed`` names it."""


def register_shipment_saga(app: snodra.App, shipments: Shipments) -> type:
    """Registers the saga on ``app`` and returns its class; its outcomes are set on ``shipments``. The class is defined
    here so that its handlers reach this app's shipments: the library builds the saga's instances itself, with no
    arguments."""

    @app.saga(SHIPMENT_SAGA)
    class Shipment:
        # The state, stored as JSON after every handling: the shipment, the polls sent, whether it is dispatched
        # and whether its order is invoiced.
        shipment_id: str = ""
        order_id: str = ""
        customer: str = ""
        polls: int = 0
        dispatched: bool = False
        invoiced: bool = False

        @snodra.saga_start("shipment_id", key=ASSOCIATION)
        async def created(self, event: ShipmentCreated, ctx: snodra.SagaContext) -> None:
            self.shipment_id, self.order_id, self.customer = event.shipment_id, event.order_id, event.customer
            # The secondary association: ``billing.InvoiceIssued`` reaches the saga by the order, keyed ``orderId``.
            ctx.associate_with("orderId", event.order_id)
            ctx.send(RequestLabel(job_id=event.shipment_id, customer=event.customer), routing_key=event.order_id)
            ctx.deadlines.schedule(PARTNER_TIMEOUT, LABEL_TIMEOUT)
            if event.customer.startswith(POLL_PREFIX):
                ctx.deadlines.schedule(POLL_EVERY, POLL_CARRIER)

        @snodra.saga_deadline(POLL_CARRIER)
        async def poll(self, ctx: snodra.SagaContext) -> None:
            """Sends the next poll and schedules the one after it."""
            self.polls += 1
            ctx.send(PollCarrier(job_id=self.shipment_id, attempt=self.polls), routing_key=self.order_id)
            ctx.deadlines.schedule(POLL_EVERY, POLL_CARRIER)

        @snodra.saga_event("shipment_id", key=ASSOCIATION)
        async def label_ready(self, event: LabelReady, ctx: snodra.SagaContext) -> None:
            if self.dispatched:
                return  # a poll recorded before the first answer answered again
            ctx.deadlines.cancel_all(LABEL_TIMEOUT)
            ctx.deadlines.cancel_all(POLL_CARRIER)
            at = shipments.settle(self.shipment_id, DISPATCHED)
            if at is None:
                log.info(
                    "the label of shipment %s is ready, and the shipment is final: nothing is published",
                    event.shipment_id,
                )
                ctx.end()
                return
            self.dispatched = True
            ctx.publish(
                ShipmentDispatched(shipment_id=self.shipment_id, order_id=self.order_id, at=at), key=self.order_id
            )
            if self.invoiced:
                ctx.deadlines.schedule(DELIVERY_TIME, DELIVER)
            else:
                ctx.deadlines.schedule(INVOICE_DEADLINE, INVOICE_TIMEOUT)

        @snodra.saga_event("order_id", key=ORDER_ASSOCIATION)
        async def invoice_issued(self, event: InvoiceIssued, ctx: snodra.SagaContext) -> None:
            """The order's invoice is issued: the shipment may be delivered. A shipment not dispatched (or final)
            only learns that its order is invoiced: its label is not ready yet, and ``label_ready`` then schedules
            ``deliver`` at once."""
            self.invoiced = True
            if self.dispatched:
                ctx.deadlines.cancel_all(INVOICE_TIMEOUT)
                ctx.deadlines.schedule(DELIVERY_TIME, DELIVER)

        @snodra.saga_deadline(DELIVER)
        async def deliver(self, ctx: snodra.SagaContext) -> None:
            ctx.send(MarkDelivered(shipment_id=self.shipment_id), routing_key=self.order_id)

        @snodra.saga_event("shipment_id", key=ASSOCIATION, end=True)
        async def delivered(self, event: ShipmentDelivered) -> None:
            pass

        @snodra.saga_deadline(LABEL_TIMEOUT, end=True)
        async def timed_out(self, ctx: snodra.SagaContext) -> None:
            self._cancel(ctx, REASON_TIMEOUT)

        @snodra.saga_deadline(INVOICE_TIMEOUT, end=True)
        async def not_invoiced(self, ctx: snodra.SagaContext) -> None:
            """The deadline of a dispatched shipment whose invoice never came: the shipment is cancelled
            ``NOT_INVOICED`` (its own cancellation only: ``orders.Fulfilment``, on the shipment's
            ``ShipmentCancelled``, cancels the order and compensates). Delivered or cancelled meanwhile, nothing is
            published."""
            if not self.dispatched or self.invoiced:
                return
            self._cancel(ctx, REASON_NOT_INVOICED)

        @snodra.saga_command_failed()
        async def failed(self, notice: snodra.SagaCommandFailed, ctx: snodra.SagaContext) -> None:
            if self.dispatched and notice.command_type == POLL_CARRIER_TYPE:
                # A poll recorded before the label was ready, given up after it: the outcome is known already.
                log.info(
                    "shipment %s is dispatched: a failed poll (%s) changes nothing", self.shipment_id, notice.reason
                )
                return
            log.info("shipment %s: %s failed for good, %s", self.shipment_id, notice.command_type, notice.reason)
            self._cancel(ctx, notice.reason)
            ctx.end()

        @snodra.saga_event("shipment_id", key=ASSOCIATION, end=True)
        async def cancelled(self, event: ShipmentCancelled) -> None:
            pass

        def _cancel(self, ctx: snodra.SagaContext, reason: str) -> None:
            """Sets the shipment ``CANCELLED`` with ``reason`` and records ``shipping.ShipmentCancelled``, unless the
            shipment is final or unknown."""
            expected = DISPATCHED if self.dispatched else CREATED
            at = shipments.settle(self.shipment_id, CANCELLED, reason, expected=expected)
            if at is None:
                log.info("shipment %s is final or unknown: it is not cancelled with %s", self.shipment_id, reason)
                return
            ctx.publish(
                ShipmentCancelled(shipment_id=self.shipment_id, order_id=self.order_id, reason=reason, at=at),
                key=self.order_id,
            )

    return Shipment
