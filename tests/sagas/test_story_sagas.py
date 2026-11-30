"""The story's partner sagas (contracts/messages.md, "The story's sagas"; contracts/partner.md): the restock saga of
example-b (the supplier), the payment saga of example-c (the gateway) and the shipment saga of example-d (the carrier).
The partner answers by the prefix of a name: the SKU for the supplier, the customer for the gateway and the carrier."""

import httpx
import pytest

from conftest import SERVICES, unique
from storykit import create, settled

pytestmark = pytest.mark.sagas

RUNNING = [name for name in ("example-b", "example-c", "example-d") if name in SERVICES]


@pytest.fixture(params=RUNNING, ids=RUNNING)
def saga(request):
    name = request.param
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        yield name, client


def _start(name, client, value) -> str:
    """Starts the saga; `value` is the SKU (example-b) or the customer (example-c, example-d). Returns the id to ask
    for. A reservation of 85 of a fresh SKU leaves a level of 15: low, so the stock asks for a restock."""
    ident = unique("job")
    if name == "example-b":
        response = client.post(f"/stock/{value}/reserve", json={"orderId": ident, "quantity": 85})
        ident = value
    else:
        response = create(client, name, ident, customer=value)
    want = 200 if name == "example-b" else 202
    assert response.status_code == want, response.text
    return ident


DONE = {"example-b": {"restockStatus": "DELIVERED", "level": 115}, "example-c": {"status": "AUTHORIZED"},
        "example-d": {"status": "DELIVERED"}}


def _failed(name, reason):
    return {"example-b": {"restockStatus": "FAILED", "restockReason": reason, "level": 15},
            "example-c": {"status": "DECLINED", "reason": reason},
            "example-d": {"status": "CANCELLED", "reason": reason}}[name]


@pytest.mark.parametrize("mode", ["webhook", "topic", "poll", "plain"])
def test_partner_answers(saga, mode):
    name, client = saga
    settled(client, name, _start(name, client, unique(mode)), DONE[name], within=40)


def test_silent_partner_times_out(saga):
    name, client = saga
    settled(client, name, _start(name, client, unique("silent")), _failed(name, "TIMEOUT"), within=60)


@pytest.mark.disruptive
def test_crashing_partner_is_an_unknown_outcome(saga):
    name, client = saga
    settled(client, name, _start(name, client, unique("crash")), _failed(name, "UNKNOWN_OUTCOME"), within=60)
    # The sandbox restarts the partner: a job of a name with no prefix is answered again.
    settled(client, name, _start(name, client, unique("plain")), DONE[name], within=90)
