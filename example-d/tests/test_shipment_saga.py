"""The shipment saga shipping.Shipment (contracts/messages.md, "The story's sagas"): the live-app tests run on the
library's in-memory stores (its hub is never reached) against a fake carrier and wait for the real deadlines (the
first poll after 2 s, the delivery 3 s after the dispatch); the pure saga cases use the library's fixture on a fake
clock."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import timedelta

import httpx2
import pytest
import snodra
from snodra.testing import SagaFixture

from example_d.events import EventsSeen, register_events
from example_d.partner import Partner, register_carrier
from example_d.shipment_saga import (
    DELIVER,
    INVOICE_DEADLINE,
    INVOICE_TIMEOUT,
    LABEL_TIMEOUT,
    POLL_CARRIER,
    POLL_EVERY,
    SHIPMENT_SAGA,
    register_shipment_saga,
)
from example_d.shipments import CANCELLED, DELIVERED, DISPATCHED, Shipments, register_shipments
from example_d.story_messages import (
    CancelShipment,
    CreateShipment,
    InvoiceIssued,
    LabelReady,
    MarkDelivered,
    PollCarrier,
    RequestLabel,
    ShipmentCancelled,
    ShipmentCreated,
    ShipmentDelivered,
    ShipmentStatus,
)


def issued(order_id: str) -> InvoiceIssued:
    """The ``billing.InvoiceIssued`` of an order, as example-e publishes it keyed by ``orderId``."""
    return InvoiceIssued(
        invoice_id=f"inv-{order_id}",
        order_id=order_id,
        customer="ada",
        sku="mug",
        amount=10,
        number=f"INV-{order_id}",
        at="2026-12-01T00:00:00Z",
    )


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
        snodra.Settings(service_name="example-d", hub_address=("127.0.0.1:1",)),
        store=store,
        event_store=snodra.MemoryEventStore(),
    )
    shipments, seen, carrier = Shipments(), EventsSeen(), FakeCarrier()
    register_shipments(app, shipments)
    register_carrier(
        app,
        Partner(
            "http://carrier.test",
            "http://example-d:8080/partner/webhook",
            "partner.example-d.events",
            transport=httpx2.MockTransport(carrier.handle),
        ),
    )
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
    reply = await app.commands.send(cmd, ShipmentStatus, routing_key=cmd.order_id)
    assert reply.status == "CREATED"


def types_seen(seen: EventsSeen, shipment_id: str) -> list[str]:
    return [event["type"] for event in seen.seen(None, shipment_id) if event["type"].startswith("shipping.")]


async def test_a_label_dispatches_then_delivers(running: Running) -> None:
    running.carrier.done = True
    await create(running.app, "ship-1", customer="poll-ada")

    def dispatched() -> None:
        assert running.shipments.get("ship-1").status == DISPATCHED
        assert types_seen(running.seen, "ship-1") == [
            "shipping.ShipmentCreated",
            "shipping.ShipmentDispatched",
        ]

    await eventually(dispatched)
    assert running.carrier.jobs == {"ship-1": "poll-ada"}
    # No deliver is sent until the order is invoiced: the shipment waits for its invoice.
    await asyncio.sleep(4.5)
    assert running.shipments.get("ship-1").status == DISPATCHED

    await running.app.events.publish(issued("ord-ship-1"), key="ord-ship-1")

    def delivered() -> None:
        assert running.shipments.get("ship-1").status == DELIVERED
        assert types_seen(running.seen, "ship-1") == [
            "shipping.ShipmentCreated",
            "shipping.ShipmentDispatched",
            "shipping.ShipmentDelivered",
        ]

    await eventually(delivered)
    # A poll recorded before the label was ready may still go out: it publishes nothing more.
    await asyncio.sleep(2.5)
    delivered()


async def test_a_shipment_without_an_invoice_is_cancelled_not_invoiced(running: Running) -> None:
    running.carrier.done = True
    await create(running.app, "ship-4", customer="poll-ada")

    def dispatched() -> None:
        assert running.shipments.get("ship-4").status == DISPATCHED

    await eventually(dispatched)

    # INVOICE_DEADLINE (15 s) passes with no billing.InvoiceIssued.
    def cancelled() -> None:
        shipment = running.shipments.get("ship-4")
        assert (shipment.status, shipment.reason) == (CANCELLED, "NOT_INVOICED")
        events = running.seen.seen("shipping.ShipmentCancelled", "ship-4")
        assert [event["payload"]["reason"] for event in events] == ["NOT_INVOICED"]

    await eventually(cancelled, within=25.0)

    async def ended() -> None:
        assert await running.store.sagas.sagas.find_live(SHIPMENT_SAGA, "shipmentId", "ship-4") == []

    await eventually(ended)


async def test_a_webhook_name_is_not_polled_and_its_delivery_dispatches(running: Running) -> None:
    await create(running.app, "ship-w", customer="webhook-ada")

    def submitted() -> None:
        assert running.carrier.jobs == {"ship-w": "webhook-ada"}

    await eventually(submitted)
    await asyncio.sleep(2.5)
    assert running.carrier.polls == 0, "a webhook- job must not be polled"
    await running.app.accept_external(
        "partner", "printed-ship-w-saga-1:0", LabelReady(shipment_id="ship-w", customer="webhook-ada")
    )

    def dispatched() -> None:
        assert running.shipments.get("ship-w").status == DISPATCHED

    await eventually(dispatched)


async def test_a_cancelled_shipment_is_not_dispatched_later(running: Running) -> None:
    await create(running.app, "ship-2", customer="poll-ada")

    def polled() -> None:
        assert running.carrier.polls >= 1

    await eventually(polled)
    reply = await running.app.commands.send(CancelShipment(shipment_id="ship-2"), ShipmentStatus)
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
    # An invoice for a shipment that is final changes nothing: no outcome, no event.
    await running.app.events.publish(issued("ord-ship-2"), key="ord-ship-2")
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


def _saga_fixture() -> tuple[SagaFixture, Shipments]:
    """The pure shipment saga, driven by the library's fixture on the in-memory store (no app traffic)."""
    app = snodra.App(
        snodra.Settings(service_name="example-d", hub_address=("127.0.0.1:1",)),
        store=snodra.MemoryStore(),
        event_store=snodra.MemoryEventStore(),
    )
    shipments = Shipments()
    return SagaFixture(register_shipment_saga(app, shipments)), shipments


async def test_the_fixture_dispatches_and_delivers_without_the_app() -> None:
    fixture, shipments = _saga_fixture()
    shipments.create(
        CreateShipment(shipment_id="ship-1", order_id="ord-1", customer="webhook-ada", sku="mug", quantity=1)
    )
    await fixture.when_event(
        ShipmentCreated(shipment_id="ship-1", order_id="ord-1", customer="webhook-ada", at="2026-12-01T00:00:00Z")
    )
    fixture.expect_dispatched_commands(RequestLabel(job_id="ship-1", customer="webhook-ada"))
    fixture.expect_scheduled_deadline(LABEL_TIMEOUT, SagaFixture.DEFAULT_TIME + timedelta(seconds=30))
    await fixture.when_time_elapses(timedelta(seconds=2))
    fixture.expect_dispatched_commands(RequestLabel(job_id="ship-1", customer="webhook-ada"))

    await fixture.when_event(LabelReady(shipment_id="ship-1", customer="webhook-ada"))
    # Not invoiced: the dispatch schedules the invoice deadline, never the delivery.
    fixture.expect_scheduled_deadline(INVOICE_TIMEOUT, SagaFixture.DEFAULT_TIME + timedelta(seconds=17))
    await fixture.when_event(issued("ord-1"))
    # The invoice cancels the deadline and schedules the delivery.
    fixture.expect_scheduled_deadline(DELIVER, SagaFixture.DEFAULT_TIME + timedelta(seconds=5))
    await fixture.when_time_elapses(timedelta(seconds=3))
    fixture.expect_dispatched_commands(
        RequestLabel(job_id="ship-1", customer="webhook-ada"), MarkDelivered(shipment_id="ship-1")
    )
    await fixture.when_event(ShipmentDelivered(shipment_id="ship-1", order_id="ord-1", at="2026-12-01T00:00:06Z"))
    fixture.expect_saga_ended()
    assert shipments.get("ship-1").status == DISPATCHED


async def test_the_fixture_cancels_not_invoiced_at_the_deadline() -> None:
    """The dispatch of a shipment whose invoice never comes: ``invoice-timeout`` settles it ``CANCELLED`` with
    ``NOT_INVOICED`` and publishes ``shipping.ShipmentCancelled``, and the saga ends. The shipment only: the order's
    compensation is ``orders.Fulfilment``'s, on the shipment's own ``ShipmentCancelled``."""
    fixture, shipments = _saga_fixture()
    shipments.create(
        CreateShipment(shipment_id="ship-4", order_id="ord-4", customer="webhook-ada", sku="mug", quantity=1)
    )
    await fixture.when_event(
        ShipmentCreated(shipment_id="ship-4", order_id="ord-4", customer="webhook-ada", at="2026-12-01T00:00:00Z")
    )
    await fixture.when_event(LabelReady(shipment_id="ship-4", customer="webhook-ada"))
    await fixture.when_time_elapses(timedelta(seconds=INVOICE_DEADLINE))
    fixture.expect_saga_ended()
    shipment = shipments.get("ship-4")
    assert (shipment.status, shipment.reason) == (CANCELLED, "NOT_INVOICED")


async def test_the_fixture_delivers_at_once_when_already_invoiced() -> None:
    """An invoice that arrives before the label: the dispatch schedules the delivery, never the deadline."""
    fixture, shipments = _saga_fixture()
    shipments.create(
        CreateShipment(shipment_id="ship-5", order_id="ord-5", customer="webhook-ada", sku="mug", quantity=1)
    )
    await fixture.when_event(
        ShipmentCreated(shipment_id="ship-5", order_id="ord-5", customer="webhook-ada", at="2026-12-01T00:00:00Z")
    )
    await fixture.when_event(issued("ord-5"))
    await fixture.when_event(LabelReady(shipment_id="ship-5", customer="webhook-ada"))
    fixture.expect_scheduled_deadline(DELIVER, SagaFixture.DEFAULT_TIME + timedelta(seconds=3))
    await fixture.when_time_elapses(timedelta(seconds=3))
    fixture.expect_dispatched_commands(
        RequestLabel(job_id="ship-5", customer="webhook-ada"), MarkDelivered(shipment_id="ship-5")
    )
    assert shipments.get("ship-5").status == DISPATCHED


async def test_the_fixture_schedules_polls_only_for_a_poll_customer() -> None:
    fixture, _ = _saga_fixture()
    await fixture.when_event(
        ShipmentCreated(shipment_id="ship-2", order_id="ord-1", customer="poll-ada", at="2026-12-01T00:00:00Z")
    )
    fixture.expect_scheduled_deadline(POLL_CARRIER, SagaFixture.DEFAULT_TIME + timedelta(seconds=POLL_EVERY))
    await fixture.when_time_elapses(timedelta(seconds=POLL_EVERY))
    fixture.expect_dispatched_commands(
        RequestLabel(job_id="ship-2", customer="poll-ada"), PollCarrier(job_id="ship-2", attempt=1)
    )


async def test_a_failed_delivery_cancels_the_shipment() -> None:
    fixture, shipments = _saga_fixture()
    shipments.create(
        CreateShipment(shipment_id="ship-3", order_id="ord-1", customer="webhook-ada", sku="mug", quantity=1)
    )
    await fixture.when_event(
        ShipmentCreated(shipment_id="ship-3", order_id="ord-1", customer="webhook-ada", at="2026-12-01T00:00:00Z")
    )
    await fixture.when_event(LabelReady(shipment_id="ship-3", customer="webhook-ada"))
    await fixture.when_event(issued("ord-1"))
    await fixture.when_time_elapses(timedelta(seconds=3))
    await fixture.when_command_failed(MarkDelivered(shipment_id="ship-3"), snodra.FailureReason.FAILED)
    fixture.expect_saga_ended()
    assert (shipments.get("ship-3").status, shipments.get("ship-3").reason) == (CANCELLED, "FAILED")


class _Context:
    """What the saga's ``failed`` handler uses of its :class:`snodra.SagaContext`: what it publishes, and the end."""

    def __init__(self) -> None:
        self.published: list[object] = []
        self.ended = False

    def publish(self, event: object, key: str | None = None) -> None:
        self.published.append(event)

    def end(self) -> None:
        self.ended = True


def _failed(command_type: str, reason: str) -> snodra.SagaCommandFailed:
    return snodra.SagaCommandFailed(
        saga_id="saga-1", command_type=command_type, idempotency_key="saga-1:4", reason=reason, message=""
    )


async def test_a_poll_that_fails_after_the_dispatch_changes_nothing() -> None:
    """A poll recorded before the label was ready and given up after it (EXHAUSTED) meets a dispatched shipment: the
    outcome is known, so it neither cancels the shipment nor ends the saga. Another command's failure still cancels."""
    app = snodra.App(
        snodra.Settings(service_name="example-d", hub_address=("127.0.0.1:1",)),
        store=snodra.MemoryStore(),
        event_store=snodra.MemoryEventStore(),
    )
    shipments = Shipments()
    saga_class = register_shipment_saga(app, shipments)
    shipments.create(CreateShipment(shipment_id="ship-1", order_id="ord-1", customer="ada", sku="mug", quantity=1))
    assert shipments.settle("ship-1", DISPATCHED) is not None
    saga = saga_class()
    saga.shipment_id, saga.order_id, saga.customer, saga.dispatched = "ship-1", "ord-1", "ada", True

    ctx = _Context()
    await saga.failed(_failed("shipping.PollCarrier", "EXHAUSTED"), ctx)
    assert (ctx.published, ctx.ended) == ([], False)
    assert shipments.get("ship-1").status == DISPATCHED

    await saga.failed(_failed("shipping.MarkDelivered", "FAILED"), ctx)
    assert [type(e) for e in ctx.published] == [ShipmentCancelled]
    assert ctx.ended
    shipment = shipments.get("ship-1")
    assert (shipment.status, shipment.reason) == (CANCELLED, "FAILED")
