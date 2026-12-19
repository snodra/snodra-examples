"""The audit processor (contracts/http.md, "Audit").

``audit`` is a named event processor: its own Kafka consumer group (``example-d.audit``), its own markers and dead
letters. It consumes every service's ``examples.AuditNote``. Its handler fails on a note whose text starts with
``fail-`` (always) or with ``poison`` while the failure switch is on: after the library's attempts the note becomes a
dead letter, and the later notes of its key are parked behind it (``SEQUENCED``) while other keys flow. A second
handler, registered with ``replay=False``, stands for a side effect that must happen once (it would notify someone):
a reset replays the first handler, never it. The reset handler records each reset before the replay.

The HTTP side publishes notes, flips the switch and lists what was handled, notified and reset; the dead letters are
in :mod:`example_d.deadletters`. The sandbox is closed; a real service puts its own authorization in front of such
endpoints.
"""

import logging
from dataclasses import asdict
from typing import Any

import snodra
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from example_d.http import ApiError, json_object, params
from example_d.messages import AuditNote, now

log = logging.getLogger("example_d.audit")

AUDIT_PROCESSOR = "audit"
FAIL_PREFIX = "fail-"
"""A note whose text starts with it always fails."""
POISON_PREFIX = "poison"
"""While the switch is on, a note whose text starts with it fails."""


def reset_view(reset: snodra.ResetContext) -> dict[str, Any]:
    """A reset as ``GET /audit/resets`` shows it. On Kafka a segment is a partition and a position an offset."""
    target = reset.target
    match target:
        case snodra.Earliest():
            text = "earliest"
        case snodra.Latest():
            text = "latest"
        case snodra.Timestamp(timestamp_ms=ms):
            text = f"timestamp {ms}"
        case snodra.Positions(positions=positions):
            text = "offsets {" + ", ".join(f"{segment}={position}" for segment, position in positions) + "}"
        case _:
            text = str(target)
    return {
        "operationId": reset.operation_id,
        "target": text,
        "ranges": [
            {"partition": _number(r.segment), "from": _number(r.start), "until": _number(r.until)} for r in reset.ranges
        ],
    }


def _number(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        return -1


class Audit:
    """What the audit processor handled, notified and reset, and its failure switch. In memory: lost on restart."""

    def __init__(self) -> None:
        self.failing = False
        self.handled: list[AuditNote] = []
        self.notified: list[AuditNote] = []
        self.resets: list[dict[str, Any]] = []

    async def handle(self, note: AuditNote) -> None:
        """The processor's handler: fails a ``fail-`` note, and a ``poison`` note while the switch is on; records the
        others."""
        if note.text.startswith(FAIL_PREFIX):
            raise RuntimeError(f"the note {note.text} fails on purpose")
        if self.failing and note.text.startswith(POISON_PREFIX):
            raise RuntimeError(f"the audit processor is failing on demand (key={note.key} text={note.text})")
        log.info("audited key=%s text=%s", note.key, note.text)
        self.handled.append(note)

    async def notify(self, note: AuditNote) -> None:
        """The second handler: each note once, also when the processor attempts the note again after the first
        handler failed on it (both run in one transaction, so a failure of either repeats both)."""
        if note not in self.notified:
            self.notified.append(note)

    async def reset(self, reset: snodra.ResetContext) -> None:
        """The reset handler: records the reset (the processor keeps no projection to clear)."""
        view = reset_view(reset)
        log.info(
            "audit reset operation=%s target=%s ranges=%d", view["operationId"], view["target"], len(view["ranges"])
        )
        self.resets.append(view)


def register_audit(app: snodra.App, audit: Audit) -> None:
    """Registers the audit processor's handler, its replay-free notifier and its reset handler."""

    @app.event_handler(processing_group=AUDIT_PROCESSOR)
    async def audit_note(note: AuditNote) -> None:
        await audit.handle(note)

    @app.event_handler(processing_group=AUDIT_PROCESSOR, replay=False)
    async def notify_note(note: AuditNote) -> None:
        await audit.notify(note)

    @app.reset_handler(AUDIT_PROCESSOR)
    async def reset_audit(reset: snodra.ResetContext) -> None:
        await audit.reset(reset)


async def publish_note(app: snodra.App, key: str, text: str) -> AuditNote:
    """Publishes an ``examples.AuditNote`` with ``at`` now, keyed by ``key``: ``POST /audit/notes``, and the built-in
    schedule."""
    note = AuditNote(key=key, text=text, at=now())
    await app.events.publish(note, key=note.key)
    return note


def audit_routes(app: snodra.App, audit: Audit) -> APIRouter:
    router = APIRouter()

    @router.post("/audit/notes")
    async def post_note(request: Request) -> JSONResponse:
        """Publishes the note with ``at`` now, keyed by its key; 202 with the note."""
        fields = json_object(await request.body(), "a note")
        key, text = fields.get("key"), fields.get("text")
        if not isinstance(key, str) or not key.strip():
            raise ApiError.bad_request("key must be a string that is not blank")
        if not isinstance(text, str):
            raise ApiError.bad_request("text must be a string (it may be empty)")
        note = await publish_note(app, key, text)
        return JSONResponse(asdict(note), status_code=202)

    @router.post("/audit/failing")
    async def set_failing(request: Request) -> dict[str, bool]:
        """``on`` is ``true`` or ``false``; anything else is a 400 and leaves the switch as it was."""
        on = params(request).get("on")
        if on not in ("true", "false"):
            raise ApiError.bad_request("on must be true or false")
        audit.failing = on == "true"
        return {"failing": audit.failing}

    @router.get("/audit/handled")
    async def handled() -> list[dict[str, Any]]:
        return [asdict(note) for note in audit.handled]

    @router.get("/audit/notified")
    async def notified() -> list[dict[str, Any]]:
        return [asdict(note) for note in audit.notified]

    @router.get("/audit/resets")
    async def resets() -> list[dict[str, Any]]:
        return list(audit.resets)

    return router
