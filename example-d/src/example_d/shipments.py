"""The shipments example-d owns in the order story (contracts/messages.md, "Shipping (example-d)"; contracts/http.md,
"The story"): this instance's shipments, in memory, the handlers of the three commands and the three queries, and their
HTTP endpoints.

A command changes the state and then publishes its event (the outbox is a database write); when the publish fails, the
change is taken back (the fact always, the status only while it is still the one the command set), so the command
fails as a whole and a repeat publishes again. It fails with the library's retryable marker (:class:`snodra.Retryable`):
a saga's relay sends it again; an HTTP caller gets the handler error. Every status change is emitted to the
``WatchShipment`` subscriptions, creation included; a change of a flag alone emits nothing. Everything here runs on the
event loop without awaiting between reading and writing the state, so no lock is needed.
"""

import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

import snodra
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from example_d.http import ApiError, BodyFields, params, path_id, wire
from example_d.messages import now
from example_d.shared import collect_list, watch, watch_params
from example_d.story_messages import (
    CancelShipment,
    CreateShipment,
    Fact,
    GetShipment,
    ListShipments,
    MarkDelivered,
    Shipment,
    ShipmentCancelled,
    ShipmentCreated,
    ShipmentDelivered,
    ShipmentStatus,
    WatchShipment,
)

log = logging.getLogger("example_d.shipments")

CREATED = "CREATED"
DISPATCHED = "DISPATCHED"
DELIVERED = "DELIVERED"
CANCELLED = "CANCELLED"
UNKNOWN = "UNKNOWN"
"""The status of a shipment this instance does not know."""
REQUESTED = "REQUESTED"
"""The reason of a shipment cancelled by ``shipping.CancelShipment``."""
SHIPMENT_PREFIX = "ship-"
"""A shipment's id is made from its order's: ``ship-<orderId>``."""

_CREATED_EVENT = "shipping.ShipmentCreated"
_DISPATCHED_EVENT = "shipping.ShipmentDispatched"
_DELIVERED_EVENT = "shipping.ShipmentDelivered"
_CANCELLED_EVENT = "shipping.ShipmentCancelled"
_OUTCOME_EVENT = {DISPATCHED: _DISPATCHED_EVENT, CANCELLED: _CANCELLED_EVENT}
"""The event of each outcome the shipment saga sets."""


class OutcomeRace(Exception):
    """A saga's outcome met a status that another outcome of the same saga set and has not committed yet (the label's
    answer and the timeout, for example): the saga's handling fails. The library attempts an event's handling twice in
    quick succession (a deadline's is left for its next claim); by then the other handling has usually committed and
    the saga is found as it left it (ended, or dispatched). An event's handling that loses both attempts is parked as
    a saga failure, and nothing is published for it."""


class Emitter(Protocol):
    """What hands a shipment's change to the subscriptions this instance serves: :class:`snodra.Updates`."""

    def emit(self, match: Callable[[WatchShipment], bool], update: Shipment) -> int: ...


@dataclass
class _Fact:
    """A story event published for an order, with the shipment it is about."""

    shipment_id: str
    type: str
    at: str


class Shipments:
    """This instance's shipments, in memory, and the story events it published for each order."""

    def __init__(self) -> None:
        self._shipments: dict[str, Shipment] = {}  # in the order they were recorded
        self._history: dict[str, list[_Fact]] = {}  # by orderId, oldest first
        self.updates: Emitter | None = None
        """Reaches the open ``WatchShipment`` subscriptions (set by :func:`register_shipments`)."""

    def _emit(self, shipment: Shipment) -> None:
        if self.updates is not None:
            snapshot = replace(shipment)
            self.updates.emit(lambda query: query.shipment_id == snapshot.shipment_id, snapshot)

    def _record(self, shipment: Shipment, type_: str, at: str) -> None:
        self._history.setdefault(shipment.order_id, []).append(_Fact(shipment.shipment_id, type_, at))

    def _drop(self, shipment_id: str, order_id: str, type_: str, at: str) -> None:
        facts = self._history.get(order_id, [])
        facts[:] = [f for f in facts if (f.shipment_id, f.type, f.at) != (shipment_id, type_, at)]
        if not facts:
            self._history.pop(order_id, None)

    def create(self, cmd: CreateShipment) -> tuple[ShipmentStatus, ShipmentCreated | None]:
        """Records the shipment ``CREATED`` and returns the event to publish; a shipment already known is unchanged and
        its current status is the reply (no event)."""
        known = self._shipments.get(cmd.shipment_id)
        if known is not None:
            return ShipmentStatus(known.shipment_id, known.status), None
        shipment = Shipment(
            shipment_id=cmd.shipment_id,
            order_id=cmd.order_id,
            customer=cmd.customer,
            sku=cmd.sku,
            quantity=cmd.quantity,
            status=CREATED,
        )
        self._shipments[cmd.shipment_id] = shipment
        event = ShipmentCreated(shipment_id=cmd.shipment_id, order_id=cmd.order_id, customer=cmd.customer, at=now())
        self._record(shipment, _CREATED_EVENT, event.at)
        self._emit(shipment)
        return ShipmentStatus(cmd.shipment_id, CREATED), event

    def forget(self, event: ShipmentCreated) -> None:
        """Takes back the create whose ``event`` could not be published: its fact goes, and the shipment too while it
        is still ``CREATED``."""
        self._drop(event.shipment_id, event.order_id, _CREATED_EVENT, event.at)
        shipment = self._shipments.get(event.shipment_id)
        if shipment is not None and shipment.status == CREATED:
            del self._shipments[event.shipment_id]
            self._emit(Shipment(shipment_id=event.shipment_id))

    def cancel(self, shipment_id: str) -> tuple[ShipmentStatus, ShipmentCancelled | None]:
        """Makes a ``CREATED`` or ``DISPATCHED`` shipment ``CANCELLED`` with the reason ``REQUESTED`` and returns the
        event to publish; a ``DELIVERED`` or ``CANCELLED`` one is unchanged, and an unknown one is ``UNKNOWN``, nothing
        recorded. It never fails."""
        shipment = self._shipments.get(shipment_id)
        if shipment is None:
            return ShipmentStatus(shipment_id, UNKNOWN), None
        if shipment.status not in (CREATED, DISPATCHED):
            return ShipmentStatus(shipment_id, shipment.status), None
        shipment.status, shipment.reason = CANCELLED, REQUESTED
        event = ShipmentCancelled(shipment_id=shipment_id, order_id=shipment.order_id, reason=REQUESTED, at=now())
        self._record(shipment, _CANCELLED_EVENT, event.at)
        self._emit(shipment)
        return ShipmentStatus(shipment_id, CANCELLED), event

    def mark_delivered(self, shipment_id: str) -> tuple[ShipmentStatus, ShipmentDelivered | None]:
        """Makes a ``DISPATCHED`` shipment ``DELIVERED`` and returns the event to publish; any other is unchanged (no
        event), an unknown one ``UNKNOWN``."""
        shipment = self._shipments.get(shipment_id)
        if shipment is None:
            return ShipmentStatus(shipment_id, UNKNOWN), None
        if shipment.status != DISPATCHED:
            return ShipmentStatus(shipment_id, shipment.status), None
        shipment.status = DELIVERED
        event = ShipmentDelivered(shipment_id=shipment_id, order_id=shipment.order_id, at=now())
        self._record(shipment, _DELIVERED_EVENT, event.at)
        self._emit(shipment)
        return ShipmentStatus(shipment_id, DELIVERED), event

    def undo(self, event: ShipmentCancelled | ShipmentDelivered, status: str, reason: str) -> None:
        """Takes back the cancel or the delivery whose ``event`` could not be published: its fact goes, and the shipment
        is again ``status`` with ``reason`` (what it was before the command) while it still has the status the command
        set."""
        cancelled = isinstance(event, ShipmentCancelled)
        type_, set_to = (_CANCELLED_EVENT, CANCELLED) if cancelled else (_DELIVERED_EVENT, DELIVERED)
        self._drop(event.shipment_id, event.order_id, type_, event.at)
        shipment = self._shipments.get(event.shipment_id)
        if shipment is None or shipment.status != set_to or (cancelled and shipment.reason != event.reason):
            return
        shipment.status, shipment.reason = status, reason
        self._emit(shipment)

    def settle(self, shipment_id: str, status: str, reason: str = "", *, expected: str = CREATED) -> str | None:
        """Sets the shipment saga's outcome, ``DISPATCHED`` or ``CANCELLED`` with its reason, before the saga records
        the event (contracts/messages.md, "The story's sagas"), and returns the event's ``at``.

        ``None``, and nothing changes, when the event must not be published: the shipment is unknown on this instance
        (lost on restart), or it is final from outside the saga (``CANCELLED`` by request, or ``DELIVERED``). The same
        outcome set again (the saga's handler attempted again after its transaction rolled back) returns the ``at`` it
        was set with. Any other status than ``expected`` (the one the saga's committed state knows: ``CREATED``, or
        ``DISPATCHED`` once the saga has dispatched) was set by another outcome of the same saga that has not committed
        yet: :class:`OutcomeRace`."""
        type_ = _OUTCOME_EVENT.get(status)
        if type_ is None:
            raise ValueError(f"{status} is no outcome of the shipment saga")
        shipment = self._shipments.get(shipment_id)
        if shipment is None:
            return None
        if (shipment.status, shipment.reason) == (status, reason):
            for fact in reversed(self._history.get(shipment.order_id, [])):
                if (fact.shipment_id, fact.type) == (shipment_id, type_):
                    return fact.at
        if shipment.status == DELIVERED or (shipment.status, shipment.reason) == (CANCELLED, REQUESTED):
            return None
        if shipment.status != expected:
            raise OutcomeRace(
                f"shipment {shipment_id} is {shipment.status} {shipment.reason}, set by another outcome of its saga"
            )
        shipment.status, shipment.reason = status, reason
        at = now()
        self._record(shipment, type_, at)
        self._emit(shipment)
        return at

    def get(self, shipment_id: str) -> Shipment:
        """The shipment, written with the status ``UNKNOWN`` when this instance does not know it."""
        shipment = self._shipments.get(shipment_id)
        return replace(shipment) if shipment is not None else Shipment(shipment_id=shipment_id)

    def by_order(self, order_id: str) -> Shipment | None:
        """The last shipment recorded with ``order_id``."""
        for shipment in reversed(self._shipments.values()):
            if shipment.order_id == order_id:
                return replace(shipment)
        return None

    def facts(self, order_id: str) -> tuple[str, list[Fact]]:
        """What this instance knows of the order: the status of its last shipment (``UNKNOWN`` when none) and the
        story events published for it, oldest first."""
        shipment = self.by_order(order_id)
        status = shipment.status if shipment is not None else UNKNOWN
        return status, [Fact(type=f.type, at=f.at) for f in self._history.get(order_id, [])]

    def _flag_order(self, order_id: str, flag: Callable[[Shipment], None]) -> None:
        for shipment in self._shipments.values():
            if shipment.order_id == order_id:
                flag(shipment)

    def paid(self, order_id: str) -> None:
        """Reacts to ``payments.PaymentCaptured``: the order's shipments are ``paid``; a flag emits nothing."""
        self._flag_order(order_id, lambda shipment: setattr(shipment, "paid", True))

    def order_cancelled(self, order_id: str) -> None:
        """Reacts to ``orders.OrderCancelled``: the order's shipments are ``orderCancelled``."""
        self._flag_order(order_id, lambda shipment: setattr(shipment, "order_cancelled", True))

    # Last in the class: the name ``list`` would hide the built-in in the annotations of the methods after it.
    def list(self, prefix: str) -> list[Shipment]:
        """The shipments whose id starts with ``prefix``, in the order they were recorded."""
        return [replace(s) for s in self._shipments.values() if s.shipment_id.startswith(prefix)]


def _retryable(event: ShipmentCreated | ShipmentCancelled | ShipmentDelivered, cause: Exception) -> snodra.Retryable:
    """The failure of a command whose ``event`` could not be published, its change taken back: retryable."""
    return snodra.Retryable(f"{type(event).__name__} of {event.shipment_id} could not be published: {cause}")


def register_shipments(app: snodra.App, shipments: Shipments) -> None:
    """Registers the shipments' handlers: the three commands, the point query, the streaming query and the
    subscription query."""

    @app.command_handler
    async def create_shipment(cmd: CreateShipment) -> ShipmentStatus:
        if not all(v.strip() for v in (cmd.shipment_id, cmd.order_id, cmd.customer, cmd.sku)) or cmd.quantity < 1:
            raise snodra.InvalidRequest("shipmentId, orderId, customer and sku must not be blank, quantity at least 1")
        reply, event = shipments.create(cmd)
        if event is not None:
            try:
                await app.events.publish(event, key=event.order_id)
            except Exception as e:
                shipments.forget(event)
                raise _retryable(event, e) from e
        return reply

    @app.command_handler
    async def cancel_shipment(cmd: CancelShipment) -> ShipmentStatus:
        before = shipments.get(cmd.shipment_id)
        reply, event = shipments.cancel(cmd.shipment_id)
        if event is not None:
            try:
                await app.events.publish(event, key=event.order_id)
            except Exception as e:
                shipments.undo(event, before.status, before.reason)
                raise _retryable(event, e) from e
        return reply

    @app.command_handler
    async def mark_delivered(cmd: MarkDelivered) -> ShipmentStatus:
        before = shipments.get(cmd.shipment_id)
        reply, event = shipments.mark_delivered(cmd.shipment_id)
        if event is not None:
            try:
                await app.events.publish(event, key=event.order_id)
            except Exception as e:
                shipments.undo(event, before.status, before.reason)
                raise _retryable(event, e) from e
        return reply

    @app.query_handler
    async def get_shipment(query: GetShipment) -> Shipment:
        return shipments.get(query.shipment_id)

    @app.streaming_query_handler
    async def list_shipments(query: ListShipments) -> AsyncIterator[Shipment]:
        for shipment in shipments.list(query.prefix):
            yield shipment

    @app.subscription_query_handler(update=Shipment)
    async def watch_shipment(query: WatchShipment) -> Shipment:
        return shipments.get(query.shipment_id)

    shipments.updates = watch_shipment


# --- HTTP (contracts/http.md, "The story") ---------------------------------------------------------------------------


def shipment_request(body: bytes) -> CreateShipment:
    """The ``shipping.CreateShipment`` of a ``POST /shipments`` body ``{orderId, customer, sku, quantity,
    shipmentId?}``: every field of its JSON type, the strings not blank, ``quantity`` at least 1, ``shipmentId``
    ``ship-<orderId>`` when left out."""
    fields = BodyFields(body, "a shipment")
    order_id = fields.text("orderId")
    customer = fields.text("customer")
    sku = fields.text("sku")
    quantity = fields.integer("quantity", 1)
    shipment_id = fields.text("shipmentId") if fields.has("shipmentId") else SHIPMENT_PREFIX + order_id
    return CreateShipment(shipment_id=shipment_id, order_id=order_id, customer=customer, sku=sku, quantity=quantity)


async def call_create(app: snodra.App, cmd: CreateShipment) -> ShipmentStatus:
    """Sends ``shipping.CreateShipment`` with the order as routing key: ``POST /shipments``, and the built-in
    schedule."""
    return await app.commands.send(cmd, ShipmentStatus, routing_key=cmd.order_id)


async def call_get(app: snodra.App, shipment_id: str) -> Shipment:
    """Sends ``shipping.GetShipment``: ``GET /shipments/{shipmentId}``, and the built-in schedule."""
    return await app.queries.send(GetShipment(shipment_id=shipment_id), Shipment)


def _known(reply: ShipmentStatus | Shipment) -> Any:
    """The reply as the handler wrote it; a 404 when the shipment is unknown to the instance that answered."""
    if reply.status == UNKNOWN:
        raise ApiError.not_found(f"no shipment {reply.shipment_id}")
    return wire(reply)


def story_routes(app: snodra.App) -> APIRouter:
    """``/shipments/**``; every request goes through the library (in-process to this instance's handlers by default,
    or through a hub: always in the sandbox, and for the streaming and subscription queries)."""
    router = APIRouter()

    @router.post("/shipments")
    async def post_shipment(request: Request) -> JSONResponse:
        cmd = shipment_request(await request.body())
        return JSONResponse(wire(await call_create(app, cmd)), status_code=202)

    @router.post("/shipments/{shipment_id}/cancel")
    async def cancel_shipment(shipment_id: str) -> Any:
        shipment_id = path_id(shipment_id, "shipmentId")
        reply = await app.commands.send(
            CancelShipment(shipment_id=shipment_id), ShipmentStatus, routing_key=shipment_id
        )
        return _known(reply)

    @router.post("/shipments/{shipment_id}/delivered")
    async def deliver_shipment(shipment_id: str) -> Any:
        shipment_id = path_id(shipment_id, "shipmentId")
        reply = await app.commands.send(MarkDelivered(shipment_id=shipment_id), ShipmentStatus, routing_key=shipment_id)
        return _known(reply)

    @router.get("/shipments")
    async def list_shipments(request: Request) -> dict[str, Any]:
        p = params(request)
        take, credit = p.integer("take", 0, 0), p.integer("credit", 64, 1)
        return await collect_list(app, ListShipments(prefix=p.get("prefix") or ""), Shipment, take, credit)

    @router.get("/shipments/{shipment_id}")
    async def get_shipment(shipment_id: str) -> Any:
        return _known(await call_get(app, path_id(shipment_id, "shipmentId")))

    @router.get("/shipments/{shipment_id}/watch")
    async def watch_shipment(shipment_id: str, request: Request) -> dict[str, Any]:
        shipment_id = path_id(shipment_id, "shipmentId")
        wanted, wait = watch_params(params(request))
        return await watch(app, WatchShipment(shipment_id=shipment_id), Shipment, Shipment, wanted, wait)

    return router
