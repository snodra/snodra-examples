"""The shipments (contracts/messages.md, "Shipping (example-d)"; contracts/http.md, "The story"): each command's rule,
the outcome a saga sets, the list, the facts, the watch's updates, the handlers on the in-memory stores and the request
bodies."""

import json
from collections.abc import AsyncIterator

import pytest
import snodra

from example_d.http import ApiError
from example_d.shipments import (
    CANCELLED,
    CREATED,
    DELIVERED,
    DISPATCHED,
    UNKNOWN,
    OutcomeRace,
    Shipments,
    register_shipments,
    shipment_request,
)
from example_d.story_messages import (
    CancelShipment,
    CreateShipment,
    Fact,
    GetShipment,
    MarkDelivered,
    Shipment,
    ShipmentCancelled,
    ShipmentCreated,
    ShipmentDelivered,
    ShipmentStatus,
    WatchShipment,
)


@pytest.fixture
async def started(store: snodra.MemoryStore) -> AsyncIterator[snodra.App]:
    """An app started on the in-memory stores (an emit needs a started app), its hub never reached and its outbox relay
    off, so the events stay in the outbox for the test to read."""
    settings = snodra.Settings(service_name="example-d", hub_address=("127.0.0.1:1",), outbox_enabled=False)
    app = snodra.App(settings, store=store, event_store=snodra.MemoryEventStore())
    yield app
    await app.shutdown(timeout=5)


class Outbox:
    """The events appended to the outbox since the last look."""

    def __init__(self, store: snodra.MemoryStore) -> None:
        self._store = store
        self._seen: set[str] = set()

    async def new(self) -> list[snodra.OutboxEntry]:
        entries = [e for e in await self._store.outbox.claim("test", 60.0, 100) if e.id not in self._seen]
        self._seen.update(e.id for e in entries)
        return entries


def command(shipment_id: str = "ship-ord-1", order_id: str = "ord-1", customer: str = "ada") -> CreateShipment:
    return CreateShipment(shipment_id=shipment_id, order_id=order_id, customer=customer, sku="mug", quantity=2)


def dispatched(shipments: Shipments, shipment_id: str = "ship-ord-1") -> None:
    assert shipments.settle(shipment_id, DISPATCHED) is not None


class _Emitter:
    """Records what the shipments hand to the open WatchShipment subscriptions (snodra.Updates.emit)."""

    def __init__(self, open_ids: list[str]) -> None:
        self.open = [WatchShipment(shipment_id=i) for i in open_ids]
        self.emitted: list[Shipment] = []

    def emit(self, match, update: Shipment) -> int:
        reached = sum(1 for query in self.open if match(query))
        if reached:
            self.emitted.append(update)
        return reached


def test_create_records_created_once() -> None:
    shipments = Shipments()

    reply, event = shipments.create(command())
    assert reply == ShipmentStatus(shipment_id="ship-ord-1", status=CREATED)
    assert isinstance(event, ShipmentCreated)
    assert (event.shipment_id, event.order_id, event.customer) == ("ship-ord-1", "ord-1", "ada")
    assert event.at.endswith("Z")
    assert shipments.get("ship-ord-1") == Shipment(
        shipment_id="ship-ord-1",
        order_id="ord-1",
        customer="ada",
        sku="mug",
        quantity=2,
        status=CREATED,
        reason="",
        paid=False,
        order_cancelled=False,
    )

    dispatched(shipments)
    again, none = shipments.create(command(customer="bob"))
    assert (again, none) == (ShipmentStatus(shipment_id="ship-ord-1", status=DISPATCHED), None)
    assert shipments.get("ship-ord-1").customer == "ada"


def test_an_unknown_shipment_is_written_unknown() -> None:
    assert Shipments().get("ship-x") == Shipment(
        shipment_id="ship-x",
        order_id="",
        customer="",
        sku="",
        quantity=0,
        status=UNKNOWN,
        reason="",
        paid=False,
        order_cancelled=False,
    )


def test_cancel_never_fails() -> None:
    shipments = Shipments()
    assert shipments.cancel("ship-x") == (ShipmentStatus(shipment_id="ship-x", status=UNKNOWN), None)
    assert shipments.get("ship-x").status == UNKNOWN
    assert shipments.list("") == []

    shipments.create(command())
    reply, event = shipments.cancel("ship-ord-1")
    assert reply == ShipmentStatus(shipment_id="ship-ord-1", status=CANCELLED)
    assert isinstance(event, ShipmentCancelled)
    assert (event.shipment_id, event.order_id, event.reason) == ("ship-ord-1", "ord-1", "REQUESTED")
    assert (shipments.get("ship-ord-1").status, shipments.get("ship-ord-1").reason) == (CANCELLED, "REQUESTED")
    assert shipments.cancel("ship-ord-1") == (ShipmentStatus(shipment_id="ship-ord-1", status=CANCELLED), None)

    shipments.create(command("ship-ord-2", "ord-2"))
    dispatched(shipments, "ship-ord-2")
    reply, event = shipments.cancel("ship-ord-2")
    assert (reply.status, event is not None) == (CANCELLED, True)

    shipments.create(command("ship-ord-3", "ord-3"))
    dispatched(shipments, "ship-ord-3")
    shipments.mark_delivered("ship-ord-3")
    assert shipments.cancel("ship-ord-3") == (ShipmentStatus(shipment_id="ship-ord-3", status=DELIVERED), None)
    assert shipments.get("ship-ord-3").status == DELIVERED


def test_mark_delivered_needs_a_dispatched_shipment() -> None:
    shipments = Shipments()
    assert shipments.mark_delivered("ship-x") == (ShipmentStatus(shipment_id="ship-x", status=UNKNOWN), None)

    shipments.create(command())
    assert shipments.mark_delivered("ship-ord-1") == (ShipmentStatus(shipment_id="ship-ord-1", status=CREATED), None)
    assert shipments.get("ship-ord-1").status == CREATED

    dispatched(shipments)
    reply, event = shipments.mark_delivered("ship-ord-1")
    assert reply == ShipmentStatus(shipment_id="ship-ord-1", status=DELIVERED)
    assert isinstance(event, ShipmentDelivered)
    assert (event.shipment_id, event.order_id) == ("ship-ord-1", "ord-1")
    assert shipments.mark_delivered("ship-ord-1") == (
        ShipmentStatus(shipment_id="ship-ord-1", status=DELIVERED),
        None,
    )

    shipments.create(command("ship-ord-2", "ord-2"))
    shipments.cancel("ship-ord-2")
    assert shipments.mark_delivered("ship-ord-2")[1] is None
    assert shipments.get("ship-ord-2").status == CANCELLED


def test_a_final_status_is_not_overwritten() -> None:
    shipments = Shipments()
    shipments.create(command())
    shipments.cancel("ship-ord-1")
    assert shipments.settle("ship-ord-1", DISPATCHED) is None
    assert shipments.settle("ship-ord-1", CANCELLED, "TIMEOUT") is None
    assert (shipments.get("ship-ord-1").status, shipments.get("ship-ord-1").reason) == (CANCELLED, "REQUESTED")

    shipments.create(command("ship-ord-2", "ord-2"))
    dispatched(shipments, "ship-ord-2")
    shipments.mark_delivered("ship-ord-2")
    assert shipments.settle("ship-ord-2", CANCELLED, "EXHAUSTED", expected=DISPATCHED) is None
    assert shipments.get("ship-ord-2").status == DELIVERED

    # A shipment this instance does not know (lost on restart): nothing is set, nothing is to be published.
    assert shipments.settle("ship-x", DISPATCHED) is None
    assert shipments.get("ship-x").status == UNKNOWN


def test_another_outcome_of_the_same_saga_is_a_race() -> None:
    shipments = Shipments()
    shipments.create(command())
    # The label's handler set DISPATCHED and has not committed: the timeout must not settle over it.
    dispatched(shipments)
    with pytest.raises(OutcomeRace):
        shipments.settle("ship-ord-1", CANCELLED, "TIMEOUT")
    assert shipments.get("ship-ord-1").status == DISPATCHED

    shipments.create(command("ship-ord-2", "ord-2"))
    assert shipments.settle("ship-ord-2", CANCELLED, "TIMEOUT") is not None
    with pytest.raises(OutcomeRace):
        shipments.settle("ship-ord-2", DISPATCHED)
    assert (shipments.get("ship-ord-2").status, shipments.get("ship-ord-2").reason) == (CANCELLED, "TIMEOUT")


def test_a_settle_run_again_gives_the_same_outcome() -> None:
    shipments = Shipments()
    shipments.create(command())
    first = shipments.settle("ship-ord-1", DISPATCHED)
    assert first is not None
    assert shipments.settle("ship-ord-1", DISPATCHED) == first
    assert [f.type for f in shipments.facts("ord-1")[1]] == ["shipping.ShipmentCreated", "shipping.ShipmentDispatched"]

    # Dispatched and committed, then a command of the saga failed for good: DISPATCHED may become CANCELLED.
    cancelled = shipments.settle("ship-ord-1", CANCELLED, "EXHAUSTED", expected=DISPATCHED)
    assert cancelled is not None
    assert shipments.settle("ship-ord-1", CANCELLED, "EXHAUSTED", expected=DISPATCHED) == cancelled
    assert (shipments.get("ship-ord-1").status, shipments.get("ship-ord-1").reason) == (CANCELLED, "EXHAUSTED")


def test_list_by_prefix_in_order() -> None:
    shipments = Shipments()
    for shipment_id in ("ship-b", "ship-a", "other", "ship-c"):
        shipments.create(command(shipment_id, f"ord-{shipment_id}"))
    assert [s.shipment_id for s in shipments.list("ship-")] == ["ship-b", "ship-a", "ship-c"]
    assert [s.shipment_id for s in shipments.list("")] == ["ship-b", "ship-a", "other", "ship-c"]
    assert shipments.list("none-") == []


def test_facts_of_an_order() -> None:
    shipments = Shipments()
    assert shipments.facts("ord-1") == (UNKNOWN, [])

    _, created = shipments.create(command())
    at = shipments.settle("ship-ord-1", DISPATCHED)
    _, delivered = shipments.mark_delivered("ship-ord-1")
    status, facts = shipments.facts("ord-1")
    assert status == DELIVERED
    assert facts == [
        Fact(type="shipping.ShipmentCreated", at=created.at),
        Fact(type="shipping.ShipmentDispatched", at=at),
        Fact(type="shipping.ShipmentDelivered", at=delivered.at),
    ]

    # Two shipments of one order: the status is the last one's, the facts are both's.
    _, second = shipments.create(command("ship-ord-1-again"))
    status, facts = shipments.facts("ord-1")
    assert status == CREATED
    assert facts[-1] == Fact(type="shipping.ShipmentCreated", at=second.at)
    assert shipments.by_order("ord-1").shipment_id == "ship-ord-1-again"
    assert shipments.by_order("ord-2") is None


def test_the_flags_of_an_order() -> None:
    shipments = Shipments()
    emitter = _Emitter(["ship-ord-1"])
    shipments.updates = emitter
    shipments.create(command())
    shipments.paid("ord-1")
    shipments.order_cancelled("ord-1")
    shipments.paid("ord-unknown")
    shipment = shipments.get("ship-ord-1")
    assert (shipment.paid, shipment.order_cancelled, shipment.status) == (True, True, CREATED)
    assert [s.status for s in emitter.emitted] == [CREATED]  # a flag alone emits nothing


def test_a_status_change_is_emitted() -> None:
    shipments = Shipments()
    emitter = _Emitter(["ship-ord-1"])
    shipments.updates = emitter
    shipments.create(command())
    shipments.create(command("ship-other", "ord-other"))
    dispatched(shipments)
    shipments.mark_delivered("ship-ord-1")
    shipments.cancel("ship-ord-1")  # unchanged: DELIVERED
    assert [s.status for s in emitter.emitted] == [CREATED, DISPATCHED, DELIVERED]
    assert all(s.shipment_id == "ship-ord-1" for s in emitter.emitted)


async def test_the_handlers_publish_once(started: snodra.App, store: snodra.MemoryStore) -> None:
    app, outbox, shipments = started, Outbox(store), Shipments()
    register_shipments(app, shipments)
    await app.start()

    first = await app.commands.send(command(), ShipmentStatus, routing_key="ord-1")
    second = await app.commands.send(command(), ShipmentStatus, routing_key="ord-1")
    assert first == second == ShipmentStatus(shipment_id="ship-ord-1", status=CREATED)
    events = await outbox.new()
    assert [(e.type_name, e.key) for e in events] == [("shipping.ShipmentCreated", "ord-1")]
    payload = json.loads(events[0].payload)
    assert payload == {
        "shipmentId": "ship-ord-1",
        "orderId": "ord-1",
        "customer": "ada",
        "at": shipments.facts("ord-1")[1][0].at,
    }

    assert await app.commands.send(MarkDelivered(shipment_id="ship-ord-1"), ShipmentStatus) == ShipmentStatus(
        shipment_id="ship-ord-1", status=CREATED
    )
    assert await app.commands.send(CancelShipment(shipment_id="ship-ord-1"), ShipmentStatus) == ShipmentStatus(
        shipment_id="ship-ord-1", status=CANCELLED
    )
    assert await app.commands.send(CancelShipment(shipment_id="ship-ord-1"), ShipmentStatus) == ShipmentStatus(
        shipment_id="ship-ord-1", status=CANCELLED
    )
    assert [(e.type_name, json.loads(e.payload)["reason"]) for e in await outbox.new()] == [
        ("shipping.ShipmentCancelled", "REQUESTED")
    ]
    got = await app.queries.send(GetShipment(shipment_id="ship-ord-1"), Shipment)
    assert (got.status, got.reason) == (CANCELLED, "REQUESTED")


async def test_a_blank_create_is_refused_by_the_handler(app: snodra.App) -> None:
    register_shipments(app, Shipments())
    with pytest.raises(snodra.HubError) as e:
        await app.commands.send(command(customer=" "), ShipmentStatus)
    # The library writes a handler's snodra.InvalidRequest as HANDLER_ERROR (0.22's shared error mapping): a command
    # refused by its handler is a 502 to a caller, never a hub protocol refusal.
    assert e.value.code == snodra.ErrorCode.HANDLER_ERROR
    assert str(e.value).startswith("shipmentId, orderId, customer and sku must not be blank")


async def test_a_failed_publish_takes_the_change_back_and_fails_retryably(
    started: snodra.App, store: snodra.MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, outbox, shipments = started, Outbox(store), Shipments()
    emitter = _Emitter(["ship-ord-1"])
    register_shipments(app, shipments)
    await app.start()
    shipments.updates = emitter
    append = store.outbox.append

    async def refused(*args, **kwargs) -> None:
        raise snodra.MessageStoreFailed("the outbox is down")

    monkeypatch.setattr(store.outbox, "append", refused)
    with pytest.raises(snodra.HubError) as failure:
        await app.commands.send(command(), ShipmentStatus)
    # The retryable marker: a saga's relay sends the command again; a caller gets HANDLER_ERROR.
    assert failure.value.code == snodra.ErrorCode.HANDLER_ERROR
    assert snodra.is_retryable(failure.value)
    assert shipments.get("ship-ord-1").status == UNKNOWN
    assert shipments.facts("ord-1") == (UNKNOWN, [])
    assert shipments.list("") == []

    # The outbox is back: a repeat creates and publishes.
    monkeypatch.setattr(store.outbox, "append", append)
    assert (await app.commands.send(command(), ShipmentStatus)).status == CREATED
    assert [e.type_name for e in await outbox.new()] == ["shipping.ShipmentCreated"]
    dispatched(shipments)

    monkeypatch.setattr(store.outbox, "append", refused)
    for refused_command in (CancelShipment(shipment_id="ship-ord-1"), MarkDelivered(shipment_id="ship-ord-1")):
        with pytest.raises(snodra.HubError) as failure:
            await app.commands.send(refused_command, ShipmentStatus)
        assert snodra.is_retryable(failure.value)
        assert (shipments.get("ship-ord-1").status, shipments.get("ship-ord-1").reason) == (DISPATCHED, "")
        assert [f.type for f in shipments.facts("ord-1")[1]] == [
            "shipping.ShipmentCreated",
            "shipping.ShipmentDispatched",
        ]
    assert [s.status for s in emitter.emitted] == [
        CREATED,
        UNKNOWN,
        CREATED,
        DISPATCHED,
        CANCELLED,
        DISPATCHED,
        DELIVERED,
        DISPATCHED,
    ]

    monkeypatch.setattr(store.outbox, "append", append)
    assert (await app.commands.send(MarkDelivered(shipment_id="ship-ord-1"), ShipmentStatus)).status == DELIVERED
    assert [e.type_name for e in await outbox.new()] == ["shipping.ShipmentDelivered"]


def test_undo_restores_only_the_status_it_set() -> None:
    shipments = Shipments()
    shipments.create(command())
    dispatched(shipments)
    _, delivered = shipments.mark_delivered("ship-ord-1")
    # Meanwhile the shipment moved on (it cannot here, but the rule holds): the fact goes, the status stays.
    shipments._shipments["ship-ord-1"].status = CANCELLED
    shipments.undo(delivered, DISPATCHED, "")
    assert shipments.get("ship-ord-1").status == CANCELLED
    assert "shipping.ShipmentDelivered" not in [f.type for f in shipments.facts("ord-1")[1]]


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        b"{}",
        b'{"customer": "ada", "sku": "mug", "quantity": 2}',
        b'{"orderId": "ord-1", "sku": "mug", "quantity": 2}',
        b'{"orderId": "ord-1", "customer": "ada", "quantity": 2}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug"}',
        b'{"orderId": " ", "customer": "ada", "sku": "mug", "quantity": 2}',
        b'{"orderId": 1, "customer": "ada", "sku": "mug", "quantity": 2}',
        b'{"orderId": true, "customer": "ada", "sku": "mug", "quantity": 2}',
        b'{"orderId": null, "customer": "ada", "sku": "mug", "quantity": 2}',
        b'{"orderId": ["o"], "customer": "ada", "sku": "mug", "quantity": 2}',
        b'{"orderId": {"o": 1}, "customer": "ada", "sku": "mug", "quantity": 2}',
        b'{"orderId": "ord-1", "customer": 7, "sku": "mug", "quantity": 2}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": false, "quantity": 2}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 0}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": -1}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": "2"}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 2.5}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 3.5}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 0.35e1}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 0.0}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 1e30}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 9223372036854775808}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 3000000000}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 2147483648}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 3e9}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": true}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": null}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 2, "shipmentId": ""}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 2, "shipmentId": null}',
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 2, "shipmentId": 5}',
    ],
)
def test_a_shipment_body_keeps_its_json_types(body: bytes) -> None:
    with pytest.raises(ApiError) as e:
        shipment_request(body)
    assert (e.value.status, e.value.code) == (400, "BAD_REQUEST")


def test_a_shipment_body() -> None:
    assert shipment_request(b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 2}') == command()
    assert shipment_request(
        b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 2, "shipmentId": "ship-own"}'
    ) == command(shipment_id="ship-own")


@pytest.mark.parametrize(
    "quantity",
    [b"2.0", b"2e0", b"0.2E1"],
)
def test_a_shipment_body_integer_is_any_number_with_an_integral_value(quantity: bytes) -> None:
    body = b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": ' + quantity + b"}"
    request = shipment_request(body)
    assert request == command()
    assert type(request.quantity) is int


def test_a_shipment_body_integer_reaches_the_32_bit_bound() -> None:
    body = b'{"orderId": "ord-1", "customer": "ada", "sku": "mug", "quantity": 2147483647}'
    assert shipment_request(body).quantity == 2147483647
