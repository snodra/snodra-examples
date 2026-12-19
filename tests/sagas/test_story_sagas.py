"""The story's partner sagas (contracts/messages.md, "The story's sagas"; contracts/partner.md): the restock saga of
example-b (the supplier), the payment saga of example-c (the gateway), the shipment saga of example-d (the carrier) and
the invoicing saga of example-e (the invoicing/tax authority). The partner answers by the prefix of a name: the SKU for
the supplier, the customer for the gateway, the carrier and the authority. example-c, example-d and example-e take the
answer by webhook, by topic or by poll (contracts/partner.md, "The saga's side")."""

import hashlib
import hmac
import json
import os
import time

import httpx
import pytest

from conftest import SERVICES, eventually, through_hub, unique
from storykit import at_post, create, events_of, settled

pytestmark = pytest.mark.sagas

RUNNING = [name for name in ("example-b", "example-c", "example-d", "example-e") if name in SERVICES]
DELIVERIES = [name for name in ("example-c", "example-d", "example-e") if name in SERVICES]
PARTNER_URL = os.environ.get("PARTNER_URL") or f"http://localhost:{os.environ.get('FAKE_PARTNER_PORT', '8095')}"


@pytest.fixture(params=RUNNING, ids=RUNNING)
def saga(request):
    name = request.param
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        yield name, client


@pytest.fixture(params=DELIVERIES, ids=DELIVERIES)
def delivery(request):
    """The services whose saga takes the partner's answer by webhook, by topic or by poll: example-c, example-d and
    example-e."""
    name = request.param
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        yield name, client


def _issue_invoice(order: str, customer: str, **fields) -> dict:
    """Starts an invoice on example-e for the order `order`, so example-d's shipment saga can deliver: `POST
    /invoices`, whose handler resolves the customer and sku from the order and the amount from the payment. Its own id
    is `inv-<order>`."""
    body = {"orderId": order, "customer": customer, "sku": "widget", "amount": 10} | fields
    response = at_post("example-e", "/invoices", body)
    assert response.status_code == 202, response.text
    return response.json()


def _start(name, client, value) -> str:
    """Starts the saga; `value` is the SKU (example-b) or the customer (example-c, example-d, example-e). Returns the
    id to ask for. A reservation of 85 of a fresh SKU leaves a level of 15: low, so the stock asks for a restock."""
    ident = unique("job")
    if name == "example-b":
        response = client.post(f"/stock/{value}/reserve", json={"orderId": ident, "quantity": 85})
        ident = value
    else:
        response = create(client, name, ident, customer=value)
        assert response.status_code == 202, response.text
        if name == "example-d":
            # The shipment saga waits for billing.InvoiceIssued: issue the order's invoice (customer `webhook-`, so the
            # saga's own answer does not depend on it), unless the test's customer is one of the failing prefixes.
            if "example-e" not in SERVICES:
                pytest.skip("example-d's shipment waits for an invoice from example-e")
            if not value.startswith(("silent-", "crash-", "noinvoice-")):
                _issue_invoice(f"ord-{ident}", f"webhook-{unique('e')}")
    want = 200 if name == "example-b" else 202
    assert response.status_code == want, response.text
    return ident


DONE = {"example-b": {"restockStatus": "DELIVERED", "level": 115}, "example-c": {"status": "AUTHORIZED"},
        "example-d": {"status": "DELIVERED"}, "example-e": {"status": "ISSUED"}}


def _failed(name, reason):
    return {"example-b": {"restockStatus": "FAILED", "restockReason": reason, "level": 15},
            "example-c": {"status": "DECLINED", "reason": reason},
            "example-d": {"status": "CANCELLED", "reason": reason},
            "example-e": {"status": "FAILED", "reason": reason}}[name]


POLL_ANSWERED = {
    "example-b": "stock.SupplierDelivered",
    "example-c": "payments.GatewayAnswered",
    "example-d": "shipping.LabelReady",
    "example-e": "billing.InvoiceReady",
}
"""The event only the poll handler publishes to the event store: the transport evidence for each mode."""


def _poll_answered(hub, name, ident) -> list[str]:
    return events_of(hub, POLL_ANSWERED[name], ident)


@pytest.mark.parametrize("mode", ["webhook", "topic", "poll", "plain"])
def test_partner_answers(saga, hub, mode):
    name, client = saga
    ident = _start(name, client, unique(mode))
    settled(client, name, ident, DONE[name], within=40)
    if mode == "poll":

        def polled() -> None:
            assert _poll_answered(hub, name, ident), f"{name} never published the poll-only event"

        eventually(polled, timeout=15)
    else:
        # A webhook-, topic- or unprefixed job is answered on the transport, not polled. The poll handler alone writes
        # this event to the store, so its absence after the outcome is the missing-transport evidence.
        time.sleep(2)
        assert _poll_answered(hub, name, ident) == [], f"{name} polled a {mode} job"


SECRET = os.environ.get("PARTNER_WEBHOOK_SECRET", "dev-only-partner-webhook-secret")
"""The partner's shared webhook secret (a dev-only value, contracts/partner.md)."""

ANSWERED = {"example-c": "payments.PaymentAuthorized", "example-d": "shipping.ShipmentDispatched",
            "example-e": "billing.InvoiceIssued"}
"""The event each service publishes when the partner's answer arrives."""


def _signed(body: bytes, secret: str = SECRET) -> dict[str, str]:
    return {"X-Snodra-Signature": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}


def _deliver(client, job_id: str, delivery: str, name: str = "webhook-ada", secret: str = SECRET) -> httpx.Response:
    body = json.dumps({"deliveryId": delivery, "jobId": job_id, "name": name}).encode()
    return client.post("/partner/webhook", content=body, headers=_signed(body, secret))


def _submitted(job_id: str) -> bool:
    """Whether fake-partner has accepted the job (its saga is running, then)."""
    return httpx.get(f"{PARTNER_URL}/jobs/{job_id}", timeout=10.0).status_code == 200


SUBMIT = {"example-c": "payments.SubmitToGateway", "example-d": "shipping.RequestLabel",
          "example-e": "billing.SubmitInvoice"}
"""The submit command each saga sends once it is live (used by `_submit_requests`, the count the scale test rides)."""


def _submit_requests(hub, hub2, name: str) -> int:
    """How many submits of this service's command the hubs have counted: port-independent proof that the saga started."""
    sender, target = f"service:{name}", f"type:{SUBMIT[name]}"
    return sum(
        edge["count"]
        for h in (hub, hub2)
        for edge in h.graph()["edges"]
        if edge["role"] == "send" and edge["from"] == sender and edge["to"] == target
    )


def _submit_requests_before(hub, hub2, name: str) -> int:
    """The submit count to compare against after the saga starts; capture it before ``_start``."""
    return _submit_requests(hub, hub2, name) if through_hub() else 0


def _await_live(name: str, ident: str, hub, hub2, before: int) -> None:
    """Waits until the saga has started: the partner has accepted its job (`jobId` = the payment, shipment or invoice
    id), or, for example-b, the SKU's restock has been ordered (`GET /stock/{sku}` reads `restockStatus` `ORDERED`).
    The hub's traffic graph is no evidence here: its counts ride a sliding window (a hub drops its oldest slot every
    30 s), so a quiet stretch between ``before`` and the submit can eat the head start the snapshot meant to give."""
    del hub, hub2, before

    if name == "example-b":

        def ordered() -> None:
            response = httpx.get(f"{SERVICES[name]}/stock/{ident}", timeout=30.0)
            assert response.status_code == 200, response.text
            assert response.json()["restockStatus"] == "ORDERED", response.text

        eventually(ordered, timeout=15)
        return

    def accepted() -> None:
        assert _submitted(ident), "the partner never accepted the job"

    eventually(accepted, timeout=15)


RECORD = {"example-c": "/payments", "example-d": "/shipments", "example-e": "/invoices"}


def test_a_webhook_with_a_wrong_signature_is_refused(delivery, hub, hub2):
    name, client = delivery
    before = _submit_requests_before(hub, hub2, name)
    ident = _start(name, client, unique("silent"))
    _await_live(name, ident, hub, hub2, before)
    response = _deliver(client, ident, unique("printed"), secret="not-the-partner's-secret")
    assert response.status_code == 401, response.text
    time.sleep(1)
    record = client.get(f"{RECORD[name]}/{ident}")
    assert record.json()["status"] == {"example-c": "PENDING", "example-d": "CREATED",
                                       "example-e": "PENDING"}[name], record.text


def test_the_same_delivery_twice_changes_nothing(delivery, hub, hub2):
    name, client = delivery
    before = _submit_requests_before(hub, hub2, name)
    ident = _start(name, client, unique("silent"))
    _await_live(name, ident, hub, hub2, before)
    delivery_id = unique("printed")
    for _ in range(2):
        response = _deliver(client, ident, delivery_id, name="silent-ada")
        assert response.status_code == 200, response.text

    def answered_once() -> None:
        seen = client.get("/events/seen", params={"type": ANSWERED[name], "contains": ident}).json()
        assert len(seen) == 1, seen

    eventually(answered_once, timeout=20)
    assert _poll_answered(hub, name, ident) == [], f"{name} polled a silent job"


def test_silent_partner_times_out(saga):
    name, client = saga
    settled(client, name, _start(name, client, unique("silent")), _failed(name, "TIMEOUT"), within=60)


@pytest.mark.disruptive
def test_crashing_partner_is_an_unknown_outcome(saga):
    name, client = saga
    settled(client, name, _start(name, client, unique("crash")), _failed(name, "UNKNOWN_OUTCOME"), within=60)
    # The sandbox restarts the partner: a job of a name with no prefix is answered again.
    settled(client, name, _start(name, client, unique("plain")), DONE[name], within=90)
