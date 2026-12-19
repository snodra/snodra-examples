"""Whole orders across the five services (contracts/messages.md, "Outcomes by prefix" and "The story's sagas";
contracts/http.md, "The story"): an order placed on example-a goes through the stock of example-b, the payment of
example-c, the shipment of example-d and the invoice of example-e, and ends as the outcome table says. The file needs
all five services."""

import time

import httpx
import pytest

from conftest import DEFAULT_URLS, SERVICES, eventually, through_hub, unique
from sandbox import compose
from storykit import at, at_post, events_of, order_ended, place

pytestmark = [
    pytest.mark.story,
    pytest.mark.skipif(set(DEFAULT_URLS) - set(SERVICES), reason="needs all five services"),
]

# The command types the fulfilment saga sends to another service, and their owners.
STEPS = {
    "stock.ReserveStock": "example-b",
    "payments.AuthorizePayment": "example-c",
    "payments.CapturePayment": "example-c",
    "shipping.CreateShipment": "example-d",
}


def _fresh_sku() -> str:
    return f"sku-{unique('s')}"


def _level(sku: str, level: int) -> dict:
    body = at("example-b", f"/stock/{sku}").json()
    assert body["level"] == level, body
    return body


def _payment(order: str, status: str) -> dict:
    response = at("example-c", f"/payments/pay-{order}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == status, body
    return body


def _shipment(order: str, status: str) -> dict:
    response = at("example-d", f"/shipments/ship-{order}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == status, body
    return body


def _invoice(order: str, status: str) -> dict:
    response = at("example-e", f"/invoices/inv-{order}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == status, body
    return body


def _flags(order: str, payment: dict, shipment: dict, invoice: dict | None = None) -> None:
    paid = at("example-c", f"/payments/pay-{order}").json()
    shipped = at("example-d", f"/shipments/ship-{order}").json()
    assert payment.items() <= paid.items(), paid
    assert shipment.items() <= shipped.items(), shipped
    if invoice is not None:
        billed = at("example-e", f"/invoices/inv-{order}").json()
        assert invoice.items() <= billed.items(), billed


def _order_flags(order: str, **flags: bool) -> dict:
    body = at("example-a", f"/orders/{order}").json()
    assert flags.items() <= body.items(), body
    return body


def _assert_no_instance(hub, hub2, service: str) -> None:
    for h in (hub, hub2):
        assert h.instances(service) == [], f"{h.base_url} still lists {service}"


def _info_answers(service: str) -> dict:
    try:
        response = at(service, "/info")
    except httpx.TransportError as error:  # still starting: no answer yet
        raise AssertionError(f"{service}: {error!r}") from error
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["service"] == service, body
    return body


def test_an_order_is_paid_shipped_and_completed():
    sku = _fresh_sku()
    order = place(unique("ada"), sku, 2)
    body = order_ended(order, "COMPLETED")
    assert (body["amount"], body["reason"], body["dispatched"]) == (20, "", True), body
    assert (body["invoiced"], body["invoiceNumber"], body["creditNoteId"]) == (True, f"INV-{order}", ""), body
    eventually(lambda: _order_flags(order, invoiced=True, invoiceStatus="ISSUED",
                                   invoiceNumber=f"INV-{order}"))
    assert at("example-c", f"/payments/pay-{order}").json()["status"] == "CAPTURED"
    shipment = _shipment(order, "DELIVERED")
    assert shipment["paid"] is True, shipment
    invoice = _invoice(order, "ISSUED")
    assert (invoice["invoiceId"], invoice["orderId"], invoice["paymentId"], invoice["number"]) == (
        f"inv-{order}", order, f"pay-{order}", f"INV-{order}"), invoice
    assert at("example-b", f"/stock/{sku}").json()["level"] == 98
    eventually(lambda: _flags(order, payment={"settled": True}, shipment={"paid": True},
                              invoice={"number": f"INV-{order}"}))


def test_the_order_facts_are_the_timeline():
    order = place(unique("ada"))
    order_ended(order, "COMPLETED")

    def timeline() -> None:
        answer = at("example-d", f"/scatter/order-facts?orderId={order}").json()
        facts = {p["result"]["service"]: ([f["type"] for f in p["result"]["facts"]], p["result"]["status"])
                 for p in answer["parts"]}
        assert facts == {
            "example-a": (["orders.OrderPlaced", "orders.OrderConfirmed", "orders.OrderCompleted"], "COMPLETED"),
            "example-b": (["stock.StockReserved"], "COMMITTED"),
            "example-c": (["payments.PaymentAuthorized", "payments.PaymentCaptured"], "CAPTURED"),
            "example-d": (["shipping.ShipmentCreated", "shipping.ShipmentDispatched", "shipping.ShipmentDelivered"],
                          "DELIVERED"),
            "example-e": (["billing.InvoiceIssued"], "ISSUED"),
        }, answer

    eventually(timeline)


def test_out_of_stock_cancels_and_releases_nothing(hub):
    order = place(unique("ada"), f"out-{unique('s')}")
    body = order_ended(order, "CANCELLED")
    assert (body["reason"], body["detail"]) == ("OUT_OF_STOCK", "stock.ReserveStock: FAILED"), body
    assert at("example-c", f"/payments/pay-{order}").status_code == 404
    assert at("example-d", f"/shipments/ship-{order}").status_code == 404
    assert at("example-e", f"/invoices/inv-{order}").status_code == 404
    # The saga still sends stock.ReleaseStock, which finds no reservation and publishes nothing.
    time.sleep(5)
    types = events_of(hub, "*", order)
    assert "orders.OrderCancelled" in types, types  # the search finds this order's events
    assert "stock.StockReleased" not in types, types
    assert at("example-a", f"/orders/{order}").json()["stockReleased"] is False


def test_a_declined_payment_cancels_and_releases(hub):
    sku = _fresh_sku()
    order = place(unique("declined"), sku, 3)
    body = order_ended(order, "CANCELLED")
    assert (body["reason"], body["detail"]) == ("PAYMENT_DECLINED", "DECLINED"), body
    eventually(lambda: _level(sku, 100))
    # The saga's stock.ReleaseStock and example-b's handler of orders.OrderCancelled: whichever comes first releases.
    eventually(lambda: _released_once(hub, order))
    time.sleep(3)
    _released_once(hub, order)
    assert at("example-d", f"/shipments/ship-{order}").status_code == 404
    assert at("example-e", f"/invoices/inv-{order}").status_code == 404


def _released_once(hub, order: str) -> None:
    types = events_of(hub, "stock.*", order)
    assert types.count("stock.StockReleased") == 1, types


@pytest.mark.parametrize("mode", ["webhook", "topic", "poll"])
def test_an_order_completes_however_the_partners_answer(mode):
    order = place(unique(mode))
    body = order_ended(order, "COMPLETED", within=90)
    assert body["invoiced"] is True, body
    eventually(lambda: _invoice(order, "ISSUED"))


def test_payment_deadline_cancels_and_nothing_reopens_it(hub):
    started = time.monotonic()
    sku = _fresh_sku()
    order = place(unique("silent"), sku)
    body = order_ended(order, "CANCELLED", within=45)
    assert 15 <= time.monotonic() - started
    assert (body["reason"], body["detail"]) == ("PAYMENT_TIMEOUT", ""), body
    eventually(lambda: _payment(order, "REFUNDED"))
    eventually(lambda: _level(sku, 100))
    time.sleep(max(0.0, 40 - (time.monotonic() - started)))  # past the payment saga's own 30 s
    assert at("example-c", f"/payments/pay-{order}").json()["status"] == "REFUNDED"
    types = events_of(hub, "payments.*", order)
    assert "payments.PaymentRefunded" in types, types  # the search finds this order's payment events
    assert "payments.PaymentDeclined" not in types, types
    final = at("example-a", f"/orders/{order}").json()
    assert (final["status"], final["reason"]) == ("CANCELLED", "PAYMENT_TIMEOUT"), final
    assert at("example-e", f"/invoices/inv-{order}").status_code == 404


def test_a_noinvoice_order_is_cancelled_not_invoiced(hub):
    sku = _fresh_sku()
    customer = unique("noinvoice")
    order = place(customer, sku)
    body = order_ended(order, "CANCELLED", within=60)
    assert (body["reason"], body["detail"]) == ("SHIPMENT_CANCELLED", "NOT_INVOICED"), body

    def end_state() -> dict:
        latest = at("example-a", f"/orders/{order}").json()
        assert (latest["dispatched"], latest["refunded"], latest["stockReleased"], latest["shipmentCancelled"]) == (
            True, True, True, True), latest
        assert (latest["invoiced"], latest["invoiceStatus"], latest["invoiceNumber"], latest["creditNoteId"]) == (
            False, "VOIDED", "", ""), latest
        return latest

    eventually(end_state)
    eventually(lambda: _payment(order, "REFUNDED"))
    shipment = eventually(lambda: _shipment(order, "CANCELLED"))
    assert shipment["reason"] == "NOT_INVOICED", shipment
    invoice = eventually(lambda: _invoice(order, "VOIDED"))
    assert (invoice["invoiceId"], invoice["orderId"], invoice["customer"], invoice["reason"], invoice["number"],
            invoice["creditNoteId"]) == (f"inv-{order}", order, customer, "ORDER_CANCELLED", "", ""), invoice
    eventually(lambda: _level(sku, 100))
    # Billing never asked the partner for a noinvoice- invoice: no InvoiceIssued (InvoiceRequested is private).
    def billing_events() -> None:
        types = events_of(hub, "billing.*", order)
        assert "billing.InvoiceVoided" in types, types
        assert "billing.InvoiceIssued" not in types, types
        assert "billing.InvoiceRequested" not in types, types

    eventually(billing_events)


def test_a_refunded_invoice_gets_a_credit_note(hub):
    order = place(unique("ada"))
    order_ended(order, "COMPLETED")
    eventually(lambda: _invoice(order, "ISSUED"))
    response = at_post("example-c", f"/payments/pay-{order}/refund")
    assert response.status_code == 200, response.text
    assert response.json() == {"paymentId": f"pay-{order}", "status": "REFUNDED"}, response.text
    invoice = eventually(lambda: _invoice(order, "CREDITED"))
    assert (invoice["creditNoteId"], invoice["reason"]) == (f"cn-{order}", "PAYMENT_REFUNDED"), invoice
    body = eventually(lambda: _order_flags(order, refunded=True, invoiceStatus="CREDITED",
                                           creditNoteId=f"cn-{order}"))
    assert body["status"] == "COMPLETED", body

    def credited() -> None:
        types = events_of(hub, "billing.*", order)
        assert types.count("billing.CreditNoteIssued") == 1, types

    eventually(credited)


def test_late_refusal_compensates_everything():
    sku = _fresh_sku()
    order = place(unique("nocapture"), sku)
    body = order_ended(order, "CANCELLED")
    assert (body["reason"], body["detail"]) == ("STEP_FAILED", "payments.CapturePayment: FAILED"), body
    eventually(lambda: _payment(order, "REFUNDED"))
    shipment = eventually(lambda: _shipment(order, "CANCELLED"))
    assert shipment["reason"] == "REQUESTED", shipment
    eventually(lambda: _level(sku, 100))
    eventually(lambda: _order_flags(order, refunded=True, stockReleased=True, shipmentCancelled=True))


def test_an_order_cancelled_on_request():
    order = place(unique("silent"))
    eventually(lambda: _payment(order, "PENDING"))
    response = at_post("example-a", f"/orders/{order}/cancel")
    assert response.status_code == 200, response.text
    assert response.json() == {"orderId": order, "status": "CANCELLED"}
    assert order_ended(order, "CANCELLED")["reason"] == "REQUESTED"
    eventually(lambda: _payment(order, "REFUNDED"))


@pytest.mark.platform
def test_the_story_is_on_the_hubs(hub, hub2):
    # Through a hub (the sandbox's default) every command crosses one, the saga's own orders.* commands and POST
    # /orders's orders.PlaceOrder too, so example-a is a sender of each. With EXAMPLES_THROUGH_HUB=false those are
    # answered inside example-a: only their owner is checked, and example-a as the sender of the four steps.
    order_ended(place(unique("ada")), "COMPLETED")
    own = {"orders.PlaceOrder": "example-a", "orders.ConfirmOrder": "example-a", "orders.CompleteOrder": "example-a"}
    sent = STEPS | own if through_hub() else STEPS
    steps = STEPS | own

    def on_the_hubs() -> None:
        problems = []
        types = {h.base_url: {t["type"]: t for t in h.types()} for h in (hub, hub2)}
        for type_, owner in steps.items():
            senders: set[str] = set()
            for base_url, known in types.items():
                entry = known.get(type_)
                if entry is None:
                    problems.append(f"{base_url}: {type_} unknown")
                    continue
                if entry["owners"] != [owner]:
                    problems.append(f"{base_url}: {type_} owners {entry['owners']}; expected [{owner!r}]")
                senders.update(entry["senders"])
            if type_ in sent and "example-a" not in senders:
                problems.append(f"{type_}: senders {sorted(senders)} lack example-a")
        assert not problems, "\n".join(problems)

    eventually(on_the_hubs)


@pytest.mark.disruptive
def test_an_order_is_held_while_payments_is_stopped_and_ends_when_it_is_back(hub, hub2):
    """While example-c is stopped, the saga's relay retries payments.AuthorizePayment and holds back what the saga
    records after it, the payment deadline's orders.CancelOrder included (contracts/messages.md, "The story's sagas"):
    the order stays PLACED past the deadline, and ends when example-c is back."""
    sku = _fresh_sku()
    compose("stop", "example-c")
    try:
        eventually(lambda: _assert_no_instance(hub, hub2, "example-c"), timeout=30)
        order = place(unique("ada"), sku)
        time.sleep(25)  # past PAYMENT_DEADLINE (20 s): its orders.CancelOrder is held back behind the payment
        body = at("example-a", f"/orders/{order}").json()
        assert (body["status"], body["reason"]) == ("PLACED", ""), body
    finally:
        compose("start", "example-c")
    eventually(lambda: _info_answers("example-c"), timeout=60)
    # The relay's next attempt comes on its backoff.
    body = order_ended(order, "CANCELLED", within=180)
    assert (body["reason"], body["detail"]) == ("PAYMENT_TIMEOUT", ""), body
    eventually(lambda: _level(sku, 100))
    # The held payments.AuthorizePayment goes through first and records the payment PENDING; the held
    # orders.CancelOrder follows it, and orders.OrderCancelled makes the saga send payments.RefundPayment (a payment
    # was requested). A PENDING or AUTHORIZED payment becomes REFUNDED, and a REFUNDED payment is never overwritten by
    # the payment saga's outcome, so the payment is determined: it exists and ends REFUNDED.
    eventually(lambda: _payment(order, "REFUNDED"))
