"""The error answers (contracts/http.md, "Errors"): a request the service refuses answers the contract's status and
body, `{"error", "message"}`, with the contract's `error` code. None of these requests reaches a hub or changes
anything."""

import pytest

from conftest import SERVICES, unique

pytestmark = pytest.mark.parity

# (what is sent, the method, the path, the query, the JSON body, the status, the `error` code)
CASES = [
    ("ring command without value", "POST", "/ring/command", None, {}, 400, "BAD_REQUEST"),
    ("ring command value not a string", "POST", "/ring/command", None, {"value": 5}, 400, "BAD_REQUEST"),
    ("ring query without value", "GET", "/ring/query", None, None, 400, "BAD_REQUEST"),
    ("rows with a negative count", "GET", "/stream/rows", {"count": "-1"}, None, 400, "BAD_REQUEST"),
    ("counter subscription without name", "GET", "/subscribe/counter", None, None, 400, "BAD_REQUEST"),
    ("failure switch neither true nor false", "POST", "/audit/failing", {"on": "maybe"}, None, 400, "BAD_REQUEST"),
    ("audit note with a blank key", "POST", "/audit/notes", None, {"key": " ", "text": "x"}, 400, "BAD_REQUEST"),
    ("audit note with a number as key", "POST", "/audit/notes", None, {"key": 5, "text": "x"}, 400, "BAD_REQUEST"),
    ("audit note with a number as text", "POST", "/audit/notes", None, {"key": "k", "text": 5}, 400, "BAD_REQUEST"),
    ("audit note with null as text", "POST", "/audit/notes", None, {"key": "k", "text": None}, 400, "BAD_REQUEST"),
    ("dead letters of an unknown processor", "GET", "/audit/dead-letters", {"processor": "nope"}, None, 400, "BAD_REQUEST"),
    ("unknown path", "GET", "/no/such/path", None, None, 404, "NOT_FOUND"),
]

# `POST /invoices` is example-e's only: its bad bodies are tested here for example-e alone.
EXAMPLE_E_CASES = [
    ("invoice without fields", "POST", "/invoices", None, {}, 400, "BAD_REQUEST"),
    ("invoice without a customer", "POST", "/invoices", None,
     {"orderId": "ord-1", "sku": "widget", "amount": 10}, 400, "BAD_REQUEST"),
    ("invoice with a blank customer", "POST", "/invoices", None,
     {"orderId": "ord-1", "customer": " ", "sku": "widget", "amount": 10}, 400, "BAD_REQUEST"),
    ("invoice without an sku", "POST", "/invoices", None,
     {"orderId": "ord-1", "customer": "ada", "amount": 10}, 400, "BAD_REQUEST"),
    ("invoice of amount 0", "POST", "/invoices", None,
     {"orderId": "ord-1", "customer": "ada", "sku": "widget", "amount": 0}, 400, "BAD_REQUEST"),
    ("invoice with a string as amount", "POST", "/invoices", None,
     {"orderId": "ord-1", "customer": "ada", "sku": "widget", "amount": "10"}, 400, "BAD_REQUEST"),
    ("invoice with a number as customer", "POST", "/invoices", None,
     {"orderId": "ord-1", "customer": 5, "sku": "widget", "amount": 10}, 400, "BAD_REQUEST"),
]


@pytest.mark.parametrize(
    ("method", "path", "params", "body", "status", "code"),
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_error_answer(service, method, path, params, body, status, code):
    _, client = service
    response = client.request(method, path, params=params, json=body)
    assert response.status_code == status, response.text
    answer = response.json()
    assert answer["error"] == code, answer
    assert isinstance(answer["message"], str), answer


@pytest.mark.parametrize(
    ("method", "path", "params", "body", "status", "code"),
    [case[1:] for case in EXAMPLE_E_CASES],
    ids=[case[0] for case in EXAMPLE_E_CASES],
)
@pytest.mark.skipif("example-e" not in SERVICES, reason="needs example-e")
def test_invoice_error_answer(service, method, path, params, body, status, code):
    """The bad bodies of `POST /invoices` (example-e's own endpoint), answered as the other bad bodies."""
    name, client = service
    if name != "example-e":
        pytest.skip("example-e's own endpoint")
    response = client.request(method, path, params=params, json=body)
    assert response.status_code == status, response.text
    answer = response.json()
    assert answer["error"] == code, answer
    assert isinstance(answer["message"], str), answer


# The integer field of each service's own create endpoint (contracts/http.md, head of the page): a number with a
# fractional part, and one beyond a 32-bit signed integer, are refused; tests/story/test_domain.py sends 3.0 to the same
# field, which is accepted.
INTEGER_FIELDS = {
    "example-a": ("/orders", {"customer": "ada", "sku": "sku-{u}"}, "quantity"),
    "example-b": ("/stock/{u}/restock", {}, "quantity"),
    "example-c": ("/payments", {"orderId": "ord-{u}", "customer": "ada"}, "amount"),
    "example-d": ("/shipments", {"orderId": "ord-{u}", "customer": "ada", "sku": "widget"}, "quantity"),
    "example-e": ("/invoices", {"orderId": "ord-{u}", "customer": "ada", "sku": "widget"}, "amount"),
}


@pytest.mark.parametrize("number", [3.5, 3000000000], ids=["fraction", "beyond-32-bits"])
def test_an_integer_with_a_fraction_or_beyond_32_bits_is_refused(service, number):
    name, client = service
    u = unique("int")
    path, fields, field = INTEGER_FIELDS[name]
    body = {k: v.replace("{u}", u) for k, v in fields.items()} | {field: number}
    response = client.post(path.replace("{u}", u), json=body)
    assert response.status_code == 400, response.text
    assert response.json()["error"] == "BAD_REQUEST", response.text
