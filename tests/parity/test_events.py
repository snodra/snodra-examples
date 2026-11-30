"""GET /events/seen (contracts/http.md): the toy events a service's `default` processor handled. Every service consumes
the five toy events, so each one sees its own and, across the ring, everyone else's."""

import httpx
import pytest

from conftest import SERVICES, eventually, unique
from toys import TOYS, check_event_payload, event_text

pytestmark = pytest.mark.parity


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
