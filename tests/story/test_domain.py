"""The story's five domains (contracts/http.md, "The story"): creating, reading, listing and watching an order
(example-a), an SKU (example-b), a payment (example-c), a shipment (example-d) and an invoice (example-e), the refusals,
and each domain's own commands. A test runs for the domains of the services that run."""

import time
from concurrent.futures import ThreadPoolExecutor, wait

import httpx
import pytest

from conftest import SERVICES, eventually, unique
from storykit import DOMAINS, create, events_of, get, settled

pytestmark = pytest.mark.story

# The shipment saga's 30 s and a margin (the same as the partner sagas' PAST_THE_DEADLINE).
PAST_THE_DEADLINE = 40
RUNNING = [name for name in DOMAINS if name in SERVICES]


@pytest.fixture(params=RUNNING, ids=RUNNING)
def domain(request):
    d = DOMAINS[request.param]
    with httpx.Client(base_url=SERVICES[d.service], timeout=30.0) as client:
        yield d, client


def _client_of(name: str):
    if name not in SERVICES:
        pytest.skip(f"{name} is not running")
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        yield client


@pytest.fixture
def stock():
    yield from _client_of("example-b")


@pytest.fixture
def payments():
    yield from _client_of("example-c")


@pytest.fixture
def shipments():
    yield from _client_of("example-d")


@pytest.fixture
def invoices():
    yield from _client_of("example-e")


def test_create_and_get(domain):
    d, client = domain
    ident = unique("dom")
    response = create(client, d.service, ident)
    assert response.status_code == d.created, response.text
    if d.service == "example-b":
        reply = response.json()
        assert (reply["level"], reply["reserved"], reply["restockStatus"]) == (105, 0, "NONE"), reply
    body = get(client, d.service, ident).json()
    assert body[d.id_field] == ident
    if d.service == "example-b":
        assert (body["level"], body["reserved"], body["restockStatus"]) == (105, 0, "NONE"), body
    else:
        initial = {"example-a": "PLACED", "example-c": "PENDING", "example-d": "CREATED",
                   "example-e": "PENDING"}[d.service]
        assert response.json() == {d.id_field: ident, "status": initial}
        assert body["status"] in d.statuses, body


def test_unknown_id(domain):
    d, client = domain
    response = get(client, d.service, unique("nope"))
    if d.service == "example-b":
        assert response.status_code == 200, response.text
        assert response.json()["level"] == 100
    else:
        assert (response.status_code, response.json()["error"]) == (404, "NOT_FOUND")


def test_list_by_prefix(domain):
    d, client = domain
    prefix = unique("list")
    ids = [f"{prefix}-{n}" for n in (1, 2, 3)]
    for ident in ids:
        assert create(client, d.service, ident).status_code == d.created
    listed = client.get(d.path, params={"prefix": prefix}).json()
    assert ([item[d.id_field] for item in listed["items"]], listed["count"]) == (ids, 3)
    taken = client.get(d.path, params={"prefix": prefix, "take": 2}).json()
    assert ([item[d.id_field] for item in taken["items"]], taken["count"]) == (ids[:2], 2)


def _open_counts(client, service: str) -> list[int]:
    response = client.get("/subscribe/open")
    assert response.status_code == 200, response.text
    counts = [entry["open"] for entry in response.json() if entry["service"] == service]
    assert counts, f"{service} is missing from /subscribe/open"
    return counts


def test_watch_sees_the_change(domain):
    d, client = domain
    ident = unique("watch")

    def watch() -> httpx.Response:
        # A client of its own: httpx clients are not shared between threads.
        with httpx.Client(base_url=SERVICES[d.service], timeout=30.0) as own:
            return own.get(f"{d.path}/{ident}/watch", params={"updates": 1, "timeoutMs": 15000})

    # Earlier subscriptions may still be closing: start from the service's own count.
    def quiet() -> None:
        assert all(count == 0 for count in _open_counts(client, d.service)), "subscriptions still open"

    eventually(quiet, timeout=30)
    before = _open_counts(client, d.service)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(watch)
        try:
            eventually(lambda: _assert_open(client, d.service), timeout=10)
            response = create(client, d.service, ident)
            assert response.status_code == d.created, response.text
        except BaseException:
            wait([pending], timeout=30)  # let the watch end without its outcome masking this failure
            raise
        answer = pending.result(timeout=30)

    assert answer.status_code == 200, answer.text
    body = answer.json()
    if d.service == "example-b":
        assert body["initial"]["level"] == 100, body
        assert body["updates"][0]["level"] == 105, body
    else:
        assert body["initial"]["status"] == "UNKNOWN", body
        assert body["updates"][0]["status"] == {"example-a": "PLACED", "example-c": "PENDING",
                                                "example-d": "CREATED", "example-e": "PENDING"}[d.service], body
    assert body["complete"] is True, body
    eventually(lambda: _assert_open_is(client, d.service, before), timeout=30)


def _assert_open(client, service: str) -> None:
    assert any(count >= 1 for count in _open_counts(client, service)), "no subscription open yet"


def _assert_open_is(client, service: str, expected: list[int]) -> None:
    assert _open_counts(client, service) == expected, f"{service} serves {_open_counts(client, service)}"


def _assert_count(hub, d, key: str, expected: int) -> None:
    types = events_of(hub, d.first_event.split(".")[0] + ".*", key)
    assert types.count(d.first_event) == expected, f"{d.first_event} keyed {key}: {types}"


def test_a_repeated_command_changes_nothing(domain, hub):
    d, client = domain
    ident, order = unique("twice"), unique("ord")
    if d.service == "example-b":
        def send():
            return client.post(f"/stock/{ident}/reserve", json={"orderId": order, "quantity": 5})

        key = order
    else:
        def send():
            return create(client, d.service, ident)

        key = ident if d.service == "example-a" else f"ord-{ident}"
    first, second = send(), send()
    assert first.status_code == second.status_code == d.created, (first.text, second.text)
    if d.service == "example-b":
        assert first.json() == second.json() == {"orderId": order, "sku": ident, "quantity": 5, "level": 95}
        assert get(client, d.service, ident).json()["level"] == 95
    eventually(lambda: _assert_count(hub, d, key, 1))
    time.sleep(3)
    _assert_count(hub, d, key, 1)


# The integer field of each domain's create (contracts/http.md, head of the page).
INTEGER_FIELD = {"example-a": "quantity", "example-b": "quantity", "example-c": "amount", "example-d": "quantity",
                 "example-e": "amount"}


def test_an_integer_field_takes_an_integral_number(domain):
    d, client = domain
    field = INTEGER_FIELD[d.service]
    refused = create(client, d.service, unique("frac"), **{field: 3.5})
    assert (refused.status_code, refused.json()["error"]) == (400, "BAD_REQUEST"), refused.text
    ident = unique("whole")
    response = create(client, d.service, ident, **{field: 3.0})
    assert response.status_code == d.created, response.text
    body = get(client, d.service, ident).json()
    value = body["level"] if d.service == "example-b" else body[field]  # a restock of 3 adds to the initial 100
    assert type(value) is int and value == (103 if d.service == "example-b" else 3), body


# (service, what is sent, method, path, JSON body, status, `error`); `{u}` is a value of this run
ERRORS = [
    ("example-a", "order without fields", "POST", "/orders", {}, 400, "BAD_REQUEST"),
    ("example-a", "order of quantity 0", "POST", "/orders", {"customer": "a-{u}", "sku": "sku-{u}", "quantity": 0}, 400,
     "BAD_REQUEST"),
    ("example-a", "order with a string as quantity", "POST", "/orders", {"customer": "a-{u}", "sku": "sku-{u}", "quantity": "1"},
     400, "BAD_REQUEST"),
    ("example-a", "cancel of an unknown order", "POST", "/orders/{u}/cancel", None, 404, "NOT_FOUND"),
    ("example-b", "reserve of quantity 0", "POST", "/stock/{u}/reserve", {"orderId": "{u}", "quantity": 0}, 400,
     "BAD_REQUEST"),
    ("example-b", "reserve out of stock", "POST", "/stock/out-{u}/reserve", {"orderId": "{u}", "quantity": 1}, 502,
     "HANDLER_ERROR"),
    ("example-b", "restock with a string as quantity", "POST", "/stock/{u}/restock", {"quantity": "5"}, 400,
     "BAD_REQUEST"),
    ("example-b", "reserve of a quantity with a fractional part", "POST", "/stock/{u}/reserve",
     {"orderId": "{u}", "quantity": 3.5}, 400, "BAD_REQUEST"),
    ("example-b", "release without orderId", "POST", "/stock/{u}/release", {}, 400, "BAD_REQUEST"),
    ("example-c", "payment without fields", "POST", "/payments", {}, 400, "BAD_REQUEST"),
    ("example-c", "payment of amount 0", "POST", "/payments", {"orderId": "{u}", "customer": "a-{u}", "amount": 0}, 400,
     "BAD_REQUEST"),
    ("example-c", "capture of an unknown payment", "POST", "/payments/{u}/capture", None, 404, "NOT_FOUND"),
    ("example-c", "refund of an unknown payment", "POST", "/payments/{u}/refund", None, 404, "NOT_FOUND"),
    ("example-d", "shipment without fields", "POST", "/shipments", {}, 400, "BAD_REQUEST"),
    ("example-d", "cancel of an unknown shipment", "POST", "/shipments/{u}/cancel", None, 404, "NOT_FOUND"),
    ("example-d", "delivery of an unknown shipment", "POST", "/shipments/{u}/delivered", None, 404, "NOT_FOUND"),
    ("example-e", "invoice without fields", "POST", "/invoices", {}, 400, "BAD_REQUEST"),
    ("example-e", "invoice of amount 0", "POST", "/invoices",
     {"orderId": "{u}", "customer": "a-{u}", "sku": "widget", "amount": 0}, 400, "BAD_REQUEST"),
    ("example-e", "invoice with a string as amount", "POST", "/invoices",
     {"orderId": "{u}", "customer": "a-{u}", "sku": "widget", "amount": "10"}, 400, "BAD_REQUEST"),
    ("example-e", "invoice with a blank customer", "POST", "/invoices",
     {"orderId": "{u}", "customer": " ", "sku": "widget", "amount": 10}, 400, "BAD_REQUEST"),
    ("example-e", "void of an unknown invoice", "POST", "/invoices/{u}/void", None, 404, "NOT_FOUND"),
    ("example-e", "credit of an unknown invoice", "POST", "/invoices/{u}/credit", None, 404, "NOT_FOUND"),
]
for _name, _domain in DOMAINS.items():
    ERRORS.append((_name, "order facts without orderId", "GET", "/scatter/order-facts", None, 400, "BAD_REQUEST"))
    ERRORS.append((_name, "list with a negative take", "GET", f"{_domain.path}?take=-1", None, 400, "BAD_REQUEST"))


def _fill(value, u: str):
    if isinstance(value, str):
        return value.replace("{u}", u)
    if isinstance(value, dict):
        return {k: _fill(v, u) for k, v in value.items()}
    return value


@pytest.mark.parametrize(
    ("name", "method", "path", "body", "status", "code"),
    [case[0:1] + case[2:] for case in ERRORS if case[0] in SERVICES],
    ids=[f"{case[0]}-{case[1]}" for case in ERRORS if case[0] in SERVICES],
)
def test_story_error_answer(name, method, path, body, status, code):
    u = unique("err")
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        response = client.request(method, _fill(path, u), json=_fill(body, u))
    assert response.status_code == status, response.text
    answer = response.json()
    assert answer["error"] == code, answer
    assert isinstance(answer["message"], str), answer


def test_reserve_and_release(stock):
    name, client = "example-b", stock
    sku, order = unique("sku"), unique("ord")
    reserved = client.post(f"/stock/{sku}/reserve", json={"orderId": order, "quantity": 10})
    assert reserved.status_code == 200, reserved.text
    assert reserved.json()["level"] == 90, reserved.json()
    assert get(client, name, sku).json()["reserved"] == 10
    released = client.post(f"/stock/{sku}/release", json={"orderId": order})
    assert (released.status_code, released.json()) == (200, {"orderId": order, "released": True})
    assert get(client, name, sku).json()["level"] == 100
    again = client.post(f"/stock/{sku}/release", json={"orderId": order})
    assert (again.status_code, again.json()) == (200, {"orderId": order, "released": False})
    assert get(client, name, sku).json()["level"] == 100


def test_capture_and_refund(payments):
    name, client = "example-c", payments
    ident = unique("pay")
    assert create(client, name, ident).status_code == 202
    settled(client, name, ident, {"status": "AUTHORIZED"})
    for action, status in (("capture", "CAPTURED"), ("capture", "CAPTURED"), ("refund", "REFUNDED"),
                           ("refund", "REFUNDED")):
        response = client.post(f"/payments/{ident}/{action}")
        assert response.status_code == 200, response.text
        assert response.json() == {"paymentId": ident, "status": status}, (action, response.json())


def test_declined_customer(payments):
    name, client = "example-c", payments
    ident = unique("pay")
    assert create(client, name, ident, customer=unique("declined")).status_code == 202
    settled(client, name, ident, {"status": "DECLINED", "reason": "DECLINED"})


def test_capture_refused(payments):
    name, client = "example-c", payments
    ident = unique("pay")
    assert create(client, name, ident, customer=unique("nocapture")).status_code == 202
    settled(client, name, ident, {"status": "AUTHORIZED"})
    response = client.post(f"/payments/{ident}/capture")
    assert response.status_code == 502, response.text
    assert response.json()["error"] == "HANDLER_ERROR", response.json()
    assert get(client, name, ident).json()["status"] == "AUTHORIZED"


def test_shipment_is_dispatched_then_delivered(shipments, invoices, hub):
    name, client = "example-d", shipments
    ident = unique("ship")
    order = f"ord-{ident}"
    assert create(client, name, ident).status_code == 202
    # The shipment waits for billing.InvoiceIssued (keyed by the order): issue the order's invoice first.
    invoice = create(invoices, "example-e", ident, customer="ada")
    assert invoice.status_code == 202, invoice.text
    settled(client, name, ident, {"status": "DELIVERED"})
    settled(invoices, "example-e", ident, {"status": "ISSUED"})

    def once() -> None:
        types = events_of(hub, "shipping.*", order)
        for event in ("shipping.ShipmentCreated", "shipping.ShipmentDispatched", "shipping.ShipmentDelivered"):
            assert types.count(event) == 1, f"{event} keyed {order}: {types}"
        billing = events_of(hub, "billing.*", order)
        assert billing.count("billing.InvoiceIssued") == 1, f"billing.InvoiceIssued keyed {order}: {billing}"

    eventually(once)


def test_cancel_shipment(shipments):
    name, client = "example-d", shipments
    ident = unique("ship")
    assert create(client, name, ident, customer=unique("silent")).status_code == 202
    cancelled = client.post(f"/shipments/{ident}/cancel")
    assert (cancelled.status_code, cancelled.json()) == (200, {"shipmentId": ident, "status": "CANCELLED"})
    assert get(client, name, ident).json()["reason"] == "REQUESTED"
    delivered = client.post(f"/shipments/{ident}/delivered")
    assert (delivered.status_code, delivered.json()["status"]) == (200, "CANCELLED")
    # Past the saga's 30 s and a margin: a cancelled shipment is never overwritten by the saga's timeout.
    time.sleep(PAST_THE_DEADLINE)
    body = get(client, name, ident).json()
    assert (body["status"], body["reason"]) == ("CANCELLED", "REQUESTED"), body
