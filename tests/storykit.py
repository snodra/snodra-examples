"""What the story's tests share (contracts/http.md, "The story"): the four domains' resources, one way to create a
record in each, and the waiting and the event browser lookups the tests use."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from conftest import eventually

STORY_EVENTS = [
    "orders.OrderPlaced", "orders.OrderConfirmed", "orders.OrderCancelled", "orders.OrderCompleted",
    "stock.StockReserved", "stock.StockReleased", "stock.StockRestocked", "stock.StockLow",
    "payments.PaymentAuthorized", "payments.PaymentDeclined", "payments.PaymentCaptured", "payments.PaymentRefunded",
    "shipping.ShipmentCreated", "shipping.ShipmentDispatched", "shipping.ShipmentDelivered", "shipping.ShipmentCancelled",
]


@dataclass(frozen=True)
class Domain:
    service: str
    path: str  # the resource: /orders, /stock, /payments, /shipments
    id_field: str  # the field that names a record in the bodies
    created: int  # the status of a create
    first_event: str  # the event a create publishes first
    statuses: frozenset[str]  # what `status` is a moment after a create (none for the stock, which has no status)


DOMAINS = {
    "example-a": Domain("example-a", "/orders", "orderId", 202, "orders.OrderPlaced",
                        frozenset({"PLACED", "CONFIRMED", "COMPLETED", "CANCELLED"})),
    "example-b": Domain("example-b", "/stock", "sku", 200, "stock.StockReserved", frozenset()),
    "example-c": Domain("example-c", "/payments", "paymentId", 202, "payments.PaymentRequested",
                        frozenset({"PENDING", "AUTHORIZED"})),
    "example-d": Domain("example-d", "/shipments", "shipmentId", 202, "shipping.ShipmentCreated",
                        frozenset({"CREATED", "DISPATCHED", "DELIVERED"})),
}


def create(client, name: str, ident: str, **fields) -> httpx.Response:
    """Creates the record `ident` in the domain of `name` (for the stock: a restock of 5 units, which touches the SKU);
    `fields` replace fields of the body."""
    if name == "example-a":
        body = {"orderId": ident, "customer": "ada", "sku": f"sku-{ident}", "quantity": 1} | fields
        return client.post("/orders", json=body)
    if name == "example-b":
        return client.post(f"/stock/{ident}/restock", json={"quantity": 5} | fields)
    if name == "example-c":
        body = {"paymentId": ident, "orderId": f"ord-{ident}", "customer": "ada", "amount": 10} | fields
        return client.post("/payments", json=body)
    body = {"shipmentId": ident, "orderId": f"ord-{ident}", "customer": "ada", "sku": "widget", "quantity": 1} | fields
    return client.post("/shipments", json=body)


def get(client, name: str, ident: str) -> httpx.Response:
    return client.get(f"{DOMAINS[name].path}/{ident}")


def settled(client, name: str, ident: str, wanted: dict, within: float = 40) -> dict:
    """Waits until `GET` of the record answers 200 and every item of `wanted` is in its body; returns the body."""

    def reached() -> dict:
        response = get(client, name, ident)
        assert response.status_code == 200, f"{name} {ident}: {response.status_code} {response.text}"
        body = response.json()
        assert wanted.items() <= body.items(), f"{name} {ident}: wanted {wanted}, got {body}"
        return body

    return eventually(reached, timeout=within, interval=0.5)


def events_of(hub, type_pattern: str, key: str) -> list[str]:
    """The `type` of the events of the last 15 minutes the hub's event browser finds for the pattern and the key."""
    since = (datetime.now(UTC) - timedelta(minutes=15)).isoformat(timespec="seconds").replace("+00:00", "Z")
    page = hub.events(**{"type": type_pattern, "key": key, "from": since})
    return [r["headers"].get("type") for r in page["results"]]
