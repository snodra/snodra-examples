"""example-d, the Python example service of the Snodra examples, on the library ``snodra-messaging``: the coin toy
(:mod:`example_d.coin`), its share of the shared queries (:mod:`example_d.shared`), the toy events it sees
(:mod:`example_d.events`) and the audit (:mod:`example_d.audit`, :mod:`example_d.deadletters`), with the HTTP API every
example service serves (:mod:`example_d.http`, :mod:`example_d.ring`). Kafka is its event store; MongoDB, through the
MongoDB add-on, its message store (the outbox, the processed events, the dead letters and the processor control).

Run it with ``python -m example_d``.
"""

import asyncio
import contextlib
import logging
from importlib.metadata import version
from typing import Any

import snodra
import uvicorn
from snodra_kafka import KafkaConfig, KafkaEventStore
from snodra_mongo import MongoConfig, MongoStore

from example_d.audit import Audit, audit_routes, register_audit
from example_d.coin import Coin, register_coin
from example_d.deadletters import HubControl, dead_letter_routes
from example_d.events import EventsSeen, event_routes, register_events
from example_d.http import build_http
from example_d.ring import ring_routes
from example_d.settings import Settings
from example_d.shared import Shared, register_shared, shared_routes
from example_d.telemetry import init_metrics

log = logging.getLogger("example_d")

LIBRARY = "snodra-messaging"
"""The library's PyPI distribution, its published name."""


def info(settings: Settings, app: snodra.App) -> dict[str, Any]:
    """``GET /info``: ``rejection`` is the message of the newest refusal of this instance's ``Register`` by any hub
    since it started (the library keeps it after a hub accepts again), or ``None``."""
    rejection = app.rejection
    return {
        "service": settings.service,
        "language": "python",
        "library": LIBRARY,
        "libraryVersion": version(LIBRARY),
        "instance": settings.instance,
        "neighbour": settings.neighbour,
        "rejection": None if rejection is None else (rejection.message or rejection.code),
    }


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    telemetry, stop_metrics = init_metrics(settings.service, settings.instance, settings.otlp_endpoint)
    try:
        await run(settings, telemetry)
    finally:
        # Also when the service could not be built or started: the meter provider's exporter thread ends with it.
        stop_metrics()


async def run(settings: Settings, telemetry: snodra.Telemetry | None) -> None:
    """Builds the app and its HTTP side, starts the app, serves, and shuts the app down."""
    # The message store: the service's own MongoDB database; start prepares its collections and indexes.
    store = MongoStore(MongoConfig(url=settings.mongo_uri, database=settings.mongo_database))
    # The event store: Kafka.
    events = KafkaEventStore(KafkaConfig.from_env())
    app = snodra.App(
        snodra.Settings.from_env(service=settings.service),
        store=store,
        event_store=events,
        telemetry=telemetry,
    )

    coin = Coin(app)
    shared = Shared(settings.service, settings.instance)
    seen = EventsSeen()
    audit = Audit()
    control = HubControl(settings.hub_http_urls, settings.hub_token_file, settings.service)
    register_coin(app, coin)
    register_shared(app, shared)
    register_events(app, seen)
    register_audit(app, audit)

    http = build_http(
        lambda: info(settings, app),
        [
            ring_routes(app, settings.service, settings.neighbour),
            event_routes(seen),
            shared_routes(app, shared),
            audit_routes(app, audit),
            dead_letter_routes(control),
        ],
    )
    server = uvicorn.Server(uvicorn.Config(http, host="0.0.0.0", port=settings.port, access_log=False))

    await app.start()
    try:
        await serve(app, server, settings)
    finally:
        log.info("shutting down")
        await app.shutdown(timeout=20)


async def serve(app: snodra.App, server: uvicorn.Server, settings: Settings) -> None:
    """Serves HTTP until SIGTERM or SIGINT, which uvicorn catches, while a task waits for a hub to confirm the
    registration (the library keeps trying in the background either way); the task is over when this returns."""

    async def await_registration() -> None:
        try:
            await app.ready(timeout=30)
        except TimeoutError:
            log.warning("no hub confirmed the registration within 30 s; still trying in the background")

    log.info("HTTP on port %d, neighbour %s", settings.port, settings.neighbour)
    ready = asyncio.create_task(await_registration())
    try:
        await server.serve()
    finally:
        ready.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await ready


if __name__ == "__main__":
    asyncio.run(main())
