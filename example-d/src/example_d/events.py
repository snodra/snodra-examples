"""The five toy events, consumed by this service's ``default`` processor: every service's, so this instance sees its own
flips and, across the ring, everyone else's toys. It keeps the last :data:`EVENTS_KEPT` in memory, newest last, for
``GET /events/seen?type=&contains=`` (contracts/http.md).
"""

import json
from collections import deque
from typing import Any

import snodra
from fastapi import APIRouter, Request

from example_d.http import params
from example_d.messages import CoinFlipped, DiceRolled, GreetingDelivered, TextReversed, TextShouted

EVENTS_KEPT = 200
"""How many events an instance keeps."""

_CODEC = snodra.JsonCodec()
_WIRE_TYPES = {
    GreetingDelivered: "examples.GreetingDelivered",
    TextShouted: "examples.TextShouted",
    TextReversed: "examples.TextReversed",
    DiceRolled: "examples.DiceRolled",
    CoinFlipped: "examples.CoinFlipped",
}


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
    """The toy events seen, newest last."""

    def __init__(self) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=EVENTS_KEPT)

    def add(self, event: object) -> None:
        """Keeps ``event`` with its wire type and its payload as the library writes it (the JSON it was read from)."""
        self._events.append({"type": _WIRE_TYPES[type(event)], "payload": json.loads(_CODEC.encode(event))})

    def seen(self, type_: str | None, contains: str | None) -> list[dict[str, Any]]:
        """The events kept, of exactly ``type_`` when given, and with a string value anywhere in the payload that
        contains ``contains`` when given."""
        return [
            event
            for event in self._events
            if (not type_ or event["type"] == type_)
            and (not contains or _has_string_containing(event["payload"], contains))
        ]


def register_events(app: snodra.App, seen: EventsSeen) -> None:
    """Registers the five handlers of the default processor."""

    @app.event_handler
    async def greeting_delivered(event: GreetingDelivered) -> None:
        seen.add(event)

    @app.event_handler
    async def text_shouted(event: TextShouted) -> None:
        seen.add(event)

    @app.event_handler
    async def text_reversed(event: TextReversed) -> None:
        seen.add(event)

    @app.event_handler
    async def dice_rolled(event: DiceRolled) -> None:
        seen.add(event)

    @app.event_handler
    async def coin_flipped(event: CoinFlipped) -> None:
        seen.add(event)


def event_routes(seen: EventsSeen) -> APIRouter:
    router = APIRouter()

    @router.get("/events/seen")
    async def events_seen(request: Request) -> list[dict[str, Any]]:
        p = params(request)
        return seen.seen(p.get("type"), p.get("contains"))

    return router
