"""GET /events/seen (contracts/http.md): the toy events a service's `default` processor handled. Every service consumes
the six toy events, so each one sees its own and, across the ring, everyone else's. The hubs show the same from their
side: the service's `default` and `audit` processors (`GET /api/v1/processors`), and the events it publishes, found
by the event browser (`GET /api/v1/events`)."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from conftest import DEFAULT_URLS, SERVICES, eventually, unique
from storykit import STORY_EVENTS, create, events_of, settled
from toys import TOYS, check_event_payload, event_text

pytestmark = pytest.mark.parity

TOY_EVENTS = {
    "examples.GreetingDelivered", "examples.TextShouted", "examples.TextReversed", "examples.DiceRolled",
    "examples.CoinFlipped", "examples.PalindromeChecked",
}
# What a service's /toy/command and /toy/query publish: its toy's event, and for example-b also TextReversed (the event
# of its query, Reverse). Every one is keyed by the value sent (contracts/messages.md).
PUBLISHED = {name: {toy.event} | ({"examples.TextReversed"} if name == "example-b" else set())
             for name, toy in TOYS.items()}
assert set().union(*PUBLISHED.values()) == TOY_EVENTS


def _toy_command(client, value: str) -> None:
    response = client.post("/toy/command", json={"value": value})
    assert response.status_code == 200, response.text


def _assert_seen(client, owner: str, value: str) -> None:
    event = TOYS[owner].event
    response = client.get("/events/seen", params={"type": event, "contains": event_text(owner, value)})
    assert response.status_code == 200, response.text
    seen = response.json()
    assert seen, f"{event} for {value!r} not seen on {client.base_url}"
    assert all(item["type"] == event for item in seen), seen
    assert any(check_event_payload(owner, value, item["payload"]) for item in seen), seen


def test_toy_event_reaches_its_owner(service):
    name, client = service
    value = unique("event")
    _toy_command(client, value)
    eventually(lambda: _assert_seen(client, name, value))


@pytest.mark.ring
def test_every_service_sees_every_toy_event(service):
    _, client = service
    clients = {other: httpx.Client(base_url=url, timeout=30.0) for other, url in SERVICES.items()}
    try:
        values = {other: unique("seen") for other in SERVICES}
        for other, value in values.items():
            _toy_command(clients[other], value)
        for other, value in values.items():
            eventually(lambda other=other, value=value: _assert_seen(client, other, value))
    finally:
        for c in clients.values():
            c.close()


def test_processors_reported(service, hub, hub2):
    name, _ = service

    def reported(h) -> None:
        processors = {p["name"]: p for p in h.processors(name)}
        assert {"default", "audit"} <= set(processors), f"{h.base_url}: {name} reports {sorted(processors)}"
        instances = len(h.instances(name))
        for processor, consumed in (("default", TOY_EVENTS | set(STORY_EVENTS)), ("audit", {"examples.AuditNote"})):
            p = processors[processor]
            assert p["subscription"] == f"{name}.{processor}", p
            assert p["instancesReporting"] == instances, f"{h.base_url}: {name}.{processor}: " \
                f"{p['instancesReporting']} instances report it, {instances} are live"
            assert consumed <= set(p["eventTypes"]), f"{h.base_url}: {name}.{processor} consumes {p['eventTypes']}"

    for h in (hub, hub2):
        eventually(lambda h=h: reported(h))


def test_event_browser_finds_toy_events(service, hub, hub2):
    name, client = service
    value = unique("browse")
    _toy_command(client, value)
    response = client.get("/toy/query", params={"value": value})
    assert response.status_code == 200, response.text
    since = (datetime.now(UTC) - timedelta(minutes=15)).isoformat(timespec="seconds").replace("+00:00", "Z")

    def found(h) -> None:
        page = h.events(**{"type": "examples.*", "key": value, "from": since})
        types = {r["headers"].get("type") for r in page["results"] if r["headers"].get("source") == name}
        assert PUBLISHED[name] <= types, f"{h.base_url}: events of {name} keyed {value}: {page['results']}"

    for h in (hub, hub2):
        eventually(lambda h=h: found(h))


@pytest.mark.ring
@pytest.mark.skipif(set(DEFAULT_URLS) - set(SERVICES), reason="needs all five services")
def test_every_service_sees_every_story_event(service, hub):
    """One order, placed on example-a for a fresh SKU of which it takes 85 (the stock goes low and is restocked), runs
    to COMPLETED and is invoiced; every service has then seen the ten events of the order and the SKU's low-stock and
    restock. The billing event is keyed by the order's id, like the order's other events."""
    _, client = service
    order, sku = unique("ord"), unique("sku")
    with httpx.Client(base_url=SERVICES["example-a"], timeout=30.0) as placer:
        response = create(placer, "example-a", order, sku=sku, quantity=85)
        assert response.status_code == 202, response.text
        settled(placer, "example-a", order, {"status": "COMPLETED"}, within=60)

    def seen(event: str, contains: str) -> None:
        response = client.get("/events/seen", params={"type": event, "contains": contains})
        assert response.status_code == 200, response.text
        assert response.json(), f"{event} for {contains} not seen on {client.base_url}"

    of_the_order = ("orders.OrderPlaced", "orders.OrderConfirmed", "orders.OrderCompleted", "stock.StockReserved",
                    "payments.PaymentAuthorized", "payments.PaymentCaptured", "shipping.ShipmentCreated",
                    "shipping.ShipmentDispatched", "shipping.ShipmentDelivered", "billing.InvoiceIssued")
    for event in of_the_order:
        eventually(lambda event=event: seen(event, order))
    for event in ("stock.StockLow", "stock.StockRestocked"):
        eventually(lambda event=event: seen(event, sku))
    def billing_event() -> None:
        assert "billing.InvoiceIssued" in events_of(hub, "billing.*", order)

    eventually(billing_event, timeout=15)
