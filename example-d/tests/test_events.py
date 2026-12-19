"""The toy and story events the default processor saw (contracts/http.md, GET /events/seen), and the flags the story
events set."""

import asyncio

import snodra

from example_d.events import EVENTS_KEPT, EventsSeen, register_events
from example_d.messages import CoinFlipped, DiceRolled, GreetingDelivered, PalindromeChecked, TextShouted
from example_d.shipments import Shipments
from example_d.story_messages import (
    CreateShipment,
    CreditNoteIssued,
    InvoiceIssued,
    InvoiceVoided,
    OrderCancelled,
    OrderCompleted,
    OrderConfirmed,
    OrderPlaced,
    PaymentAuthorized,
    PaymentCaptured,
    PaymentDeclined,
    PaymentRefunded,
    ShipmentCancelled,
    ShipmentCreated,
    ShipmentDelivered,
    ShipmentDispatched,
    StockLow,
    StockReleased,
    StockReserved,
    StockRestocked,
)

AT = "2026-11-30T12:00:00.000Z"
STORY_EVENT_NAMES = [
    "orders.OrderPlaced",
    "orders.OrderConfirmed",
    "orders.OrderCancelled",
    "orders.OrderCompleted",
    "stock.StockReserved",
    "stock.StockReleased",
    "stock.StockRestocked",
    "stock.StockLow",
    "payments.PaymentAuthorized",
    "payments.PaymentDeclined",
    "payments.PaymentCaptured",
    "payments.PaymentRefunded",
    "shipping.ShipmentCreated",
    "shipping.ShipmentDispatched",
    "shipping.ShipmentDelivered",
    "shipping.ShipmentCancelled",
    "billing.InvoiceIssued",
    "billing.InvoiceVoided",
    "billing.CreditNoteIssued",
]


def test_events_are_filtered_by_type_and_by_any_string_value() -> None:
    seen = EventsSeen()
    seen.add(GreetingDelivered(id="g-1", name="Ada", at="2026-11-30T12:00:00Z"))
    seen.add(PalindromeChecked(word="racecar", palindrome=True, at="2026-11-30T12:00:03Z"))
    seen.add(DiceRolled(player="Ada", value=4, at="2026-11-30T12:00:01Z"))
    seen.add(TextShouted(text="BOB", at="2026-11-30T12:00:02Z"))

    assert [e["type"] for e in seen.seen(None, "Ada")] == ["examples.GreetingDelivered", "examples.DiceRolled"]
    assert seen.seen("examples.PalindromeChecked", "race") == [
        {
            "type": "examples.PalindromeChecked",
            "payload": {"word": "racecar", "palindrome": True, "at": "2026-11-30T12:00:03Z"},
        }
    ]
    assert seen.seen("examples.DiceRolled", None) == [
        {"type": "examples.DiceRolled", "payload": {"player": "Ada", "value": 4, "at": "2026-11-30T12:00:01Z"}}
    ]
    assert seen.seen(None, "ada") == []  # case-sensitive
    assert len(seen.seen(None, "12:00:0")) == 4  # any string field, `at` included
    assert seen.seen("examples.CoinFlipped", None) == []


def test_only_the_newest_events_are_kept() -> None:
    seen = EventsSeen()
    for n in range(EVENTS_KEPT + 5):
        seen.add(CoinFlipped(caller=f"c{n}", side="heads", at="2026-11-30T12:00:00Z"))
    events = seen.seen(None, None)
    assert len(events) == EVENTS_KEPT
    assert events[0]["payload"]["caller"] == "c5"
    assert events[-1]["payload"]["caller"] == f"c{EVENTS_KEPT + 4}"


async def test_the_story_events_are_seen_and_set_the_flags_of_the_order() -> None:
    """On an app started on the in-memory stores: every story event is recorded, and PaymentCaptured and OrderCancelled
    set the flags of the order's shipment (contracts/messages.md, "Plain event handlers")."""
    app = snodra.App(
        snodra.Settings(service_name="example-d", hub_address=("127.0.0.1:1",)),
        store=snodra.MemoryStore(),
        event_store=snodra.MemoryEventStore(),
    )
    seen, shipments = EventsSeen(), Shipments()
    register_events(app, seen, shipments)
    shipments.create(CreateShipment(shipment_id="ship-ord-9", order_id="ord-9", customer="ada", sku="mug", quantity=1))
    events = [
        OrderPlaced(order_id="ord-9", customer="ada", sku="mug", quantity=1, amount=10, at=AT),
        OrderConfirmed(order_id="ord-9", at=AT),
        OrderCancelled(order_id="ord-9", reason="REQUESTED", detail="", at=AT),
        OrderCompleted(order_id="ord-9", at=AT),
        StockReserved(order_id="ord-9", sku="mug", quantity=1, level=99, at=AT),
        StockReleased(order_id="ord-9", sku="mug", quantity=1, level=100, at=AT),
        StockRestocked(sku="mug-ord-9", quantity=100, level=200, at=AT),
        StockLow(sku="mug-ord-9", level=10, restock_id="r-1", at=AT),
        PaymentAuthorized(payment_id="pay-ord-9", order_id="ord-9", amount=10, at=AT),
        PaymentDeclined(payment_id="pay-ord-9", order_id="ord-9", reason="DECLINED", at=AT),
        PaymentCaptured(payment_id="pay-ord-9", order_id="ord-9", amount=10, at=AT),
        PaymentRefunded(payment_id="pay-ord-9", order_id="ord-9", amount=10, at=AT),
        ShipmentCreated(shipment_id="ship-ord-9", order_id="ord-9", customer="ada", at=AT),
        ShipmentDispatched(shipment_id="ship-ord-9", order_id="ord-9", at=AT),
        ShipmentDelivered(shipment_id="ship-ord-9", order_id="ord-9", at=AT),
        ShipmentCancelled(shipment_id="ship-ord-9", order_id="ord-9", reason="TIMEOUT", at=AT),
        InvoiceIssued(
            invoice_id="inv-ord-9", order_id="ord-9", customer="ada", sku="mug", amount=10, number="INV-ord-9", at=AT
        ),
        InvoiceVoided(invoice_id="inv-ord-9", order_id="ord-9", reason="ORDER_CANCELLED", at=AT),
        CreditNoteIssued(
            credit_note_id="cn-ord-9", invoice_id="inv-ord-9", order_id="ord-9", amount=10, reason="REQUESTED", at=AT
        ),
    ]
    await app.start()
    try:
        for event in events:
            await app.events.publish(event, key="ord-9")
        for _ in range(100):
            if len(seen.seen(None, "ord-9")) >= len(events):
                break
            await asyncio.sleep(0.1)
    finally:
        await app.shutdown(timeout=5)

    assert sorted(e["type"] for e in seen.seen(None, "ord-9")) == sorted(STORY_EVENT_NAMES)
    assert seen.seen("stock.StockLow", None) == [
        {"type": "stock.StockLow", "payload": {"sku": "mug-ord-9", "level": 10, "restockId": "r-1", "at": AT}}
    ]
    shipment = shipments.get("ship-ord-9")
    assert (shipment.paid, shipment.order_cancelled, shipment.status) == (True, True, "CREATED")
