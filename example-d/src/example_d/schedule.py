"""The built-in schedule (contracts/http.md, "GET /schedule"): while it is on, once registered with a hub, this
instance runs a round after a wait drawn uniformly between the bounds (from a generator seeded with its instance's host
name), again and again. A round calls the same functions the HTTP endpoints call, in the contract's order, and goes on
after a failed step; it logs one line.

| Variable | Default | Meaning |
|---|---|---|
| EXAMPLES_SCHEDULE | on | ``on`` or ``off`` |
| EXAMPLES_SCHEDULE_MIN | 30s | the shortest wait before a round: a whole number followed by ``ms``, ``s`` or ``m`` |
| EXAMPLES_SCHEDULE_MAX | 60s | the longest, not below the shortest |
"""

import asyncio
import logging
import os
import random
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import snodra
from fastapi import APIRouter

from example_d.audit import publish_note
from example_d.facts import order_facts
from example_d.http import ApiError, to_api_error
from example_d.messages import now
from example_d.ring import RingCaller
from example_d.shared import Shared, collect_rows, scatter, watch_counter
from example_d.shipments import SHIPMENT_PREFIX, UNKNOWN, call_create, call_get
from example_d.story_messages import CreateShipment

log = logging.getLogger("example_d.schedule")

SUBSCRIBE_TIMEOUT = 5.0
"""How long ``counter.subscribe`` waits for the initial result, and then for the update of its own increment, in
seconds."""
REGISTRATION_WAIT = 5.0
"""How long one wait for the hub's confirmation of the registration lasts before the next, in seconds."""

_DURATION = re.compile(r"([0-9]+)(ms|s|m)")
_UNIT = {"ms": 0.001, "s": 1.0, "m": 60.0}


def _duration(name: str, text: str) -> float:
    """``text`` in seconds: a whole number followed by ``ms``, ``s`` or ``m``."""
    match = _DURATION.fullmatch(text)
    if match is None:
        raise ValueError(f"{name}: {text!r} is not a duration (a whole number followed by ms, s or m)")
    return int(match.group(1)) * _UNIT[match.group(2)]


@dataclass(frozen=True)
class ScheduleSettings:
    """The schedule's settings; ``min`` and ``max`` in seconds, ``min_text`` and ``max_text`` the bounds as given,
    which ``GET /schedule`` shows."""

    enabled: bool
    min: float
    max: float
    min_text: str
    max_text: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> "ScheduleSettings":
        """The settings from ``environ``; a blank variable counts as unset. A wrong value is a ``ValueError`` whose text
        is ``<VARIABLE>: <what is wrong>``."""

        def value(name: str, fallback: str) -> str:
            return (environ.get(name) or "").strip() or fallback

        switch = value("EXAMPLES_SCHEDULE", "on")
        if switch not in ("on", "off"):
            raise ValueError(f"EXAMPLES_SCHEDULE: {switch!r} is neither on nor off")
        min_text = value("EXAMPLES_SCHEDULE_MIN", "30s")
        max_text = value("EXAMPLES_SCHEDULE_MAX", "60s")
        min_ = _duration("EXAMPLES_SCHEDULE_MIN", min_text)
        max_ = _duration("EXAMPLES_SCHEDULE_MAX", max_text)
        if min_ > max_:
            raise ValueError(f"EXAMPLES_SCHEDULE_MIN: {min_text} is greater than EXAMPLES_SCHEDULE_MAX ({max_text})")
        return cls(switch == "on", min_, max_, min_text, max_text)


def new_run() -> str:
    """A run: 6 lower-case hex characters from the OS random source, never from the schedule's generator (seeded by
    host name, it would repeat after a restart)."""
    return secrets.token_hex(3)


def round_value(service: str, run: str, r: int) -> str:
    """The value ``v`` of round ``r`` of the run ``run``: ``<service>-<run>-r<r>``."""
    return f"{service}-{run}-r{r}"


def toy_value(service: str, v: str, r: int) -> str:
    """The toy command's value in round ``r``, whose value is ``v``: on the services with a partner saga (example-a,
    example-b) the prefix makes the partner answer by webhook, by polling or on the topic in turn; elsewhere ``v`` as
    it is."""
    if service not in ("example-a", "example-b"):
        return v
    return {0: f"webhook-{v}", 1: f"poll-{v}", 2: f"topic-{v}"}.get(r % 4, v)


def story_value(v: str, r: int) -> str:
    """The story's value in round ``r``, whose value is ``v``: the prefix makes the partner answer by webhook, by
    polling or on the topic in turn, ``v`` as it is every fourth round."""
    return {0: f"webhook-{v}", 1: f"poll-{v}", 2: f"topic-{v}"}.get(r % 4, v)


class Schedule:
    """The schedule's settings, what it has done, and its rounds."""

    def __init__(self, settings: ScheduleSettings, app: snodra.App, ring: RingCaller, shared: Shared) -> None:
        self.settings = settings
        self._app = app
        self._ring = ring
        self._shared = shared
        self._rounds = 0
        self._last: dict[str, Any] | None = None
        self._run = new_run()
        """This process's run: unique per start, so a round's values never repeat those of an earlier start."""

    def view(self) -> dict[str, Any]:
        """``GET /schedule``'s answer: the settings, the rounds run so far, and the last one (``None`` before the
        first)."""
        return {
            "enabled": self.settings.enabled,
            "min": self.settings.min_text,
            "max": self.settings.max_text,
            "rounds": self._rounds,
            "last": self._last,
        }

    async def run(self) -> None:
        """Runs the schedule until the task is cancelled (the service stops): nothing when it is off; else, once a hub
        has confirmed the registration, a round after each wait."""
        if not self.settings.enabled:
            return
        while True:
            try:
                await self._app.ready(timeout=REGISTRATION_WAIT)
                break
            except TimeoutError:
                pass
        generator = random.Random(self._shared.instance)
        r = 0
        while True:
            await asyncio.sleep(generator.uniform(self.settings.min, self.settings.max))
            r += 1
            result = await self.round(r)
            failed = ",".join(step["step"] for step in result["steps"] if not step["ok"])
            log.info("schedule round=%d outcome=%s failed=%s", r, result["outcome"], failed)
            self._rounds, self._last = r, result

    async def round(self, r: int) -> dict[str, Any]:
        """Round ``r``: every step in order, with ``v`` = ``<service>-<run>-r<r>``."""
        at = now()
        service = self._shared.service
        v = round_value(service, self._run, r)

        async def subscribe() -> None:
            watch = await watch_counter(self._app, v, 1, SUBSCRIBE_TIMEOUT, lambda: self._shared.increment(v))
            if not any(u["service"] == service and u["instance"] == self._shared.instance for u in watch["updates"]):
                raise ApiError(504, "TIMEOUT", f"no update of its own increment within {SUBSCRIBE_TIMEOUT:g} s")

        shipment_id = SHIPMENT_PREFIX + v

        async def create() -> None:
            cmd = CreateShipment(
                shipment_id=shipment_id, order_id=v, customer=story_value(v, r), sku="widget", quantity=1
            )
            await call_create(self._app, cmd)

        async def get() -> None:
            if (await call_get(self._app, shipment_id)).status == UNKNOWN:
                raise ApiError.not_found(f"no shipment {shipment_id}")

        calls: list[tuple[str, Callable[[], Awaitable[object]]]] = [
            ("story.command", create),
            ("story.query", get),
            ("toy.command", lambda: self._ring.toy_command(toy_value(service, v, r))),
            ("toy.query", lambda: self._ring.toy_query(v)),
            ("ring.command", lambda: self._ring.ring_command(v)),
            ("ring.query", lambda: self._ring.ring_query(v)),
            ("inventory.scatter", lambda: scatter(self._app, "widget", 0)),
            ("facts.scatter", lambda: order_facts(self._app, v)),
            ("rows.stream", lambda: collect_rows(self._app, 20, 8)),
            ("counter.subscribe", subscribe),
            ("audit.note", lambda: publish_note(self._app, v, f"fail-{v}" if r % 6 == 0 else v)),
        ]
        steps = []
        for name, call in calls:
            try:
                await call()
                steps.append({"step": name, "ok": True, "error": None})
            except Exception as e:
                error = to_api_error(e)
                steps.append({"step": name, "ok": False, "error": f"{error.code}: {error.message}"})
        outcome = "ok" if all(step["ok"] for step in steps) else "failed"
        return {"round": r, "at": at, "outcome": outcome, "steps": steps}


def schedule_routes(schedule: Schedule) -> APIRouter:
    router = APIRouter()

    @router.get("/schedule")
    async def get_schedule() -> dict[str, Any]:
        return schedule.view()

    return router
