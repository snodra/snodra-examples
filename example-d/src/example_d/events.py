"""The six toy events and the nineteen story events, consumed by this service's ``default`` processor: every service's,
so this instance sees its own flips and shipments and, across the ring, everyone else's toys and the whole story. It
keeps the last :data:`EVENTS_KEPT` in memory, newest last, for ``GET /events/seen?type=&contains=``
(contracts/http.md); two story events also set flags of the order's shipments.
"""

import json
from collections import deque
from collections.abc import Callable
from typing import Any

import snodra
from fastapi import APIRouter, Request

from example_d.http import params
from example_d.messages import TOY_EVENTS
from example_d.schemas import WIRE_NAMES
from example_d.shipments import Shipments
from example_d.story_messages import STORY_EVENTS, OrderCancelled, PaymentCaptured

EVENTS_KEPT = 200
"""How many events an instance keeps."""

_CODEC = snodra.JsonCodec()


def _has_string_containing(value: Any, text: str) -> bool:
    """Whether any string value of ``value``, at any depth, contains ``text`` (case-sensitive)."""
    if isinstance(value, str):
        return text in value
    if isinstance(value, list):
        return any(_has_string_containing(item, text) for item in value)
    if isinstance(value, dict):
        return any(_has_string_containing(item, text) for item in value.values())
    return False


class EventsSeen:
    """The toy and story events seen, newest last."""

    def __init__(self) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=EVENTS_KEPT)

    def add(self, event: object) -> None:
        """Keeps ``event`` with its wire type and its payload as the library writes it (the JSON it was read from)."""
        self._events.append({"type": WIRE_NAMES[type(event)], "payload": json.loads(_CODEC.encode(event))})

    def seen(self, type_: str | None, contains: str | None) -> list[dict[str, Any]]:
        """The events kept, of exactly ``type_`` when given, and with a string value anywhere in the payload that
        contains ``contains`` when given."""
        return [
            event
            for event in self._events
            if (not type_ or event["type"] == type_)
            and (not contains or _has_string_containing(event["payload"], contains))
        ]


def _reactions(shipments: Shipments) -> dict[type, Callable[[Any], None]]:
    """What example-d does with a story event besides recording it (contracts/messages.md, "Plain event handlers"):
    the flags of the order's shipments."""
    return {
        PaymentCaptured: lambda event: shipments.paid(event.order_id),
        OrderCancelled: lambda event: shipments.order_cancelled(event.order_id),
    }


def _handler(event_type: type, seen: EventsSeen, react: Callable[[Any], None] | None) -> Callable[[Any], Any]:
    """The default processor's handler of ``event_type``: records the event, then reacts to it. Its first parameter is
    annotated with ``event_type``, which is how the library knows the type it handles."""

    async def handle(event: Any) -> None:
        seen.add(event)
        if react is not None:
            react(event)

    handle.__annotations__ = {"event": event_type, "return": None}
    handle.__name__ = handle.__qualname__ = f"see_{WIRE_NAMES[event_type].replace('.', '_')}"
    return handle


def register_events(app: snodra.App, seen: EventsSeen, shipments: Shipments) -> None:
    """Registers one handler per toy and story event in the default processor (25). The events the shipment saga also
    consumes (``shipping.ShipmentCreated``, ``shipping.LabelReady``, the shipment's outcomes) are here as record-only
    handlers beside their saga handlers, and ``billing.InvoiceIssued`` follows that pattern: its reaction — the
    delivery wait — is the SAGA's, this one records it only."""
    reactions = _reactions(shipments)
    for event_type in (*TOY_EVENTS, *STORY_EVENTS):
        app.event_handler(_handler(event_type, seen, reactions.get(event_type)))


def event_routes(seen: EventsSeen) -> APIRouter:
    router = APIRouter()

    @router.get("/events/seen")
    async def events_seen(request: Request) -> list[dict[str, Any]]:
        p = params(request)
        return seen.seen(p.get("type"), p.get("contains"))

    return router
