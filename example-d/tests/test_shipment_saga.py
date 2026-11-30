"""The shipment saga shipping.Shipment (contracts/messages.md, "The story's sagas"), on an app started on the library's
in-memory stores (its hub is never reached: the saga's own commands are answered in-process), against a fake carrier.
These tests wait for the saga's real deadlines (the first poll after 2 s, the delivery 3 s after the dispatch)."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import httpx2
import pytest
import snodra

from example_d.events import EventsSeen, register_events
from example_d.partner import Partner, register_carrier
from example_d.shipment_saga import SHIPMENT_SAGA, register_shipment_saga
from example_d.shipments import CANCELLED, DELIVERED, Shipments, register_shipments
from example_d.story_messages import CancelShipment, CreateShipment, ShipmentStatus


class FakeCarrier:
    """fake-partner as the carrier: accepts every job, reads DONE once ``done`` is set, and with ``crash`` breaks the
    connection after reading the submit."""

    def __init__(self) -> None:
        self.done = False
        self.crash = False
        self.jobs: dict[str, str] = {}
        self.polls = 0

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            if self.crash:
                raise httpx2.RemoteProtocolError("Server disconnected without sending a response.", request=request)
            body = json.loads(request.content)
            self.jobs[body["jobId"]] = body["name"]
            return httpx2.Response(200, json={"jobId": body["jobId"], "status": "ACCEPTED", "duplicate": False})
        job = request.url.path.removeprefix("/jobs/")
        self.polls += 1
        if job not in self.jobs:
            return httpx2.Response(404, text="no such job")
        status = "DONE" if self.done else "PENDING"
        return httpx2.Response(200, json={"jobId": job, "name": self.jobs[job], "status": status})


@dataclass
class Running:
    app: snodra.App
    store: snodra.MemoryStore
    shipments: Shipments
    seen: EventsSeen
    carrier: FakeCarrier = field(default_factory=FakeCarrier)


@pytest.fixture
async def running() -> AsyncIterator[Running]:
    store = snodra.MemoryStore()
    app = snodra.App(
        snodra.Settings(service="example-d", hubs=("127.0.0.1:1",)),
        store=store,
        event_store=snodra.MemoryEventStore(),
    )
    shipments, seen, carrier = Shipments(), EventsSeen(), FakeCarrier()
    register_shipments(app, shipments)
    register_carrier(app, Partner("http://carrier.test", transport=httpx2.MockTransport(carrier.handle)))
    register_shipment_saga(app, shipments)
    register_events(app, seen, shipments)
    await app.start()
    try:
        yield Running(app, store, shipments, seen, carrier)
    finally:
        await app.shutdown(timeout=5)


async def eventually(check: Callable[[], object], within: float = 20.0) -> None:
    """Runs ``check`` (a function or a coroutine function) until it raises no ``AssertionError``, for ``within``
    seconds at most."""
    async with asyncio.timeout(within):
        while True:
            try:
                result = check()
                if asyncio.iscoroutine(result):
                    await result
                return
            except AssertionError:
                await asyncio.sleep(0.2)


async def create(app: snodra.App, shipment_id: str, customer: str = "ada") -> None:
    cmd = CreateShipment(
        shipment_id=shipment_id, order_id=f"ord-{shipment_id}", customer=customer, sku="mug", quantity=1
    )
    reply = await app.send(cmd, ShipmentStatus, routing_key=cmd.order_id)
    assert reply.status == "CREATED"


def types_seen(seen: EventsSeen, shipment_id: str) -> list[str]:
    return [event["type"] for event in seen.seen(None, shipment_id) if event["type"].startswith("shipping.")]


async def test_a_label_dispatches_then_delivers(running: Running) -> None:
    running.carrier.done = True
    await create(running.app, "ship-1")

    def delivered() -> None:
        assert running.shipments.get("ship-1").status == DELIVERED
        assert types_seen(running.seen, "ship-1") == [
            "shipping.ShipmentCreated",
            "shipping.ShipmentDispatched",
            "shipping.ShipmentDelivered",
        ]

    await eventually(delivered)
    assert running.carrier.jobs == {"ship-1": "ada"}
    # A poll recorded before the label was ready may still go out: it publishes nothing more.
    await asyncio.sleep(2.5)
    delivered()


async def test_a_cancelled_shipment_is_not_dispatched_later(running: Running) -> None:
    await create(running.app, "ship-2")

    def polled() -> None:
        assert running.carrier.polls >= 1

    await eventually(polled)
    reply = await running.app.send(CancelShipment(shipment_id="ship-2"), ShipmentStatus)
    assert reply.status == CANCELLED

    async def ended() -> None:
        assert await running.store.sagas.sagas.find_live(SHIPMENT_SAGA, "shipmentId", "ship-2") == []

    # The carrier stays pending until the saga has ended on the shipment's ShipmentCancelled.
    await eventually(ended)
    running.carrier.done = True
    await asyncio.sleep(4.5)

    shipment = running.shipments.get("ship-2")
    assert (shipment.status, shipment.reason) == (CANCELLED, "REQUESTED")
    assert types_seen(running.seen, "ship-2") == ["shipping.ShipmentCreated", "shipping.ShipmentCancelled"]


async def test_an_unknown_outcome_cancels_the_shipment(running: Running) -> None:
    running.carrier.crash = True
    await create(running.app, "ship-3", customer="crash-ada")

    def cancelled() -> None:
        shipment = running.shipments.get("ship-3")
        assert (shipment.status, shipment.reason) == (CANCELLED, "UNKNOWN_OUTCOME")
        events = running.seen.seen("shipping.ShipmentCancelled", "ship-3")
        assert [event["payload"]["reason"] for event in events] == ["UNKNOWN_OUTCOME"]

    await eventually(cancelled)

    async def ended() -> None:
        assert await running.store.sagas.sagas.find_live(SHIPMENT_SAGA, "shipmentId", "ship-3") == []

    await eventually(ended)
