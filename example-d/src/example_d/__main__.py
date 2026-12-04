"""example-d, the Python example service of the Snodra examples, on the library ``snodra-messaging``: the coin toy
(:mod:`example_d.coin`), the shipments of the order story (:mod:`example_d.shipments`), their saga
(:mod:`example_d.shipment_saga`) and the carrier it calls (:mod:`example_d.partner`), its share of the shared queries
(:mod:`example_d.shared`, :mod:`example_d.facts`), the events it sees (:mod:`example_d.events`) and the audit
(:mod:`example_d.audit`, :mod:`example_d.deadletters`), with the HTTP API every example service serves
(:mod:`example_d.http`, :mod:`example_d.ring`) and the built-in schedule that calls it (:mod:`example_d.schedule`).
Kafka is its event store (and carries its partner reply topic); MongoDB, through the MongoDB add-on, its message store
(the outbox, the processed events, the dead letters, the processor control, the sagas, their deadlines and the external
calls).

Run it with ``python -m example_d``.
"""

import asyncio
import contextlib
import logging
import sys
from importlib.metadata import version
from typing import Any

import snodra
import uvicorn
from snodra_kafka import ExternalSourceConfig, KafkaConfig, KafkaEventStore, KafkaExternalSource
from snodra_mongo import MongoConfig, MongoStore

from example_d.audit import Audit, audit_routes, register_audit
from example_d.coin import Coin, register_coin
from example_d.deadletters import HubControl, dead_letter_routes
from example_d.events import EventsSeen, event_routes, register_events
from example_d.facts import facts_routes, register_facts
from example_d.http import build_http, partner_routes
from example_d.partner import Partner, register_carrier, register_partner_topic
from example_d.ring import RingCaller, ring_routes
from example_d.schedule import Schedule, ScheduleSettings, schedule_routes
from example_d.settings import Settings
from example_d.shared import Shared, register_shared, shared_routes
from example_d.shipment_saga import register_shipment_saga
from example_d.shipments import Shipments, register_shipments, story_routes
from example_d.telemetry import init_metrics

log = logging.getLogger("example_d")

LIBRARY = "snodra-messaging"
"""The library's PyPI distribution, its published name."""


def info(settings: Settings, app: snodra.App, through_hub: bool) -> dict[str, Any]:
    """``GET /info``: ``rejection`` is the message of the newest refusal of this instance's ``Register`` by any hub
    since it started (the library keeps it after a hub accepts again), or ``None``; ``throughHub`` is the library's
    ``always_route_through_hub`` (``SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB``)."""
    rejection = app.rejection
    return {
        "service": settings.service,
        "language": "python",
        "library": LIBRARY,
        "libraryVersion": version(LIBRARY),
        "instance": settings.instance,
        "neighbour": settings.neighbour,
        "rejection": None if rejection is None else (rejection.message or rejection.code),
        "throughHub": through_hub,
    }


async def main(schedule_settings: ScheduleSettings) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    telemetry, stop_metrics = init_metrics(settings.service, settings.instance, settings.otlp_endpoint)
    try:
        await run(settings, schedule_settings, telemetry)
    finally:
        # Also when the service could not be built or started: the meter provider's exporter thread ends with it.
        stop_metrics()


async def run(settings: Settings, schedule_settings: ScheduleSettings, telemetry: snodra.Telemetry | None) -> None:
    """Builds the app, its HTTP side and its schedule, starts the app, serves, and shuts the app down."""
    # The message store: the service's own MongoDB database; start prepares its collections and indexes.
    store = MongoStore(MongoConfig(url=settings.mongo_uri, database=settings.mongo_database))
    # The event store: Kafka.
    events = KafkaEventStore(KafkaConfig.from_env())
    # The partner's reply topic: a source of its own, read beside the service's event store (contracts/partner.md).
    partner_topic = KafkaExternalSource("partner", settings.service, ExternalSourceConfig(topic=settings.partner_topic))
    library = snodra.Settings.from_env(service=settings.service)
    app = snodra.App(
        library,
        store=store,
        event_store=events,
        telemetry=telemetry,
    )

    coin = Coin(app)
    shared = Shared(settings.service, settings.instance)
    seen = EventsSeen()
    audit = Audit()
    shipments = Shipments()
    control = HubControl(settings.hub_http_urls, settings.hub_token_file, settings.service)
    register_coin(app, coin)
    register_shared(app, shared)
    register_shipments(app, shipments)
    register_carrier(app, Partner(settings.partner_url, settings.partner_reply_webhook, settings.partner_topic))
    register_partner_topic(app, partner_topic)
    register_shipment_saga(app, shipments)
    register_facts(app, settings.service, settings.instance, shipments)
    register_events(app, seen, shipments)
    register_audit(app, audit)
    schedule = Schedule(schedule_settings, app, RingCaller(app, settings.service, settings.neighbour), shared)

    http = build_http(
        lambda: info(settings, app, library.always_route_through_hub),
        [
            schedule_routes(schedule),
            ring_routes(app, settings.service, settings.neighbour),
            event_routes(seen),
            shared_routes(app, shared),
            story_routes(app),
            partner_routes(app, settings),
            facts_routes(app),
            audit_routes(app, audit),
            dead_letter_routes(control),
        ],
    )
    server = uvicorn.Server(uvicorn.Config(http, host="0.0.0.0", port=settings.port, access_log=False))

    await app.start()
    try:
        await serve(app, server, settings, schedule)
    finally:
        log.info("shutting down")
        await app.shutdown(timeout=20)


async def serve(app: snodra.App, server: uvicorn.Server, settings: Settings, schedule: Schedule) -> None:
    """Serves HTTP until SIGTERM or SIGINT, which uvicorn catches, while a task waits for a hub to confirm the
    registration (the library keeps trying in the background either way) and another runs the built-in schedule; both
    tasks are over when this returns, before the app shuts down (the round in flight is dropped, nothing is logged for
    it)."""

    async def await_registration() -> None:
        try:
            await app.ready(timeout=30)
        except TimeoutError:
            log.warning("no hub confirmed the registration within 30 s; still trying in the background")

    log.info("HTTP on port %d, neighbour %s", settings.port, settings.neighbour)
    tasks = [asyncio.create_task(await_registration()), asyncio.create_task(schedule.run())]
    try:
        await server.serve()
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task


if __name__ == "__main__":
    # The schedule's settings first: a wrong value stops the service with one line, `<VARIABLE>: <what is wrong>`.
    try:
        schedule_settings = ScheduleSettings.from_env()
    except ValueError as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    asyncio.run(main(schedule_settings))
