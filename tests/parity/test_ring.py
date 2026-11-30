"""POST /ring/command and GET /ring/query (contracts/http.md, "The ring and the toy"): the neighbour's toy, through the
hub. The neighbour must be running."""

import pytest

from conftest import NEIGHBOUR, unique
from toys import TOYS, check_command_reply, check_query_reply

pytestmark = [pytest.mark.parity, pytest.mark.ring]


def _ring_command(client, neighbour: str, value: str) -> None:
    response = client.post("/ring/command", json={"value": value})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target"] == neighbour
    assert body["type"] == TOYS[neighbour].command
    check_command_reply(neighbour, value, body["reply"])


def test_ring_command(service):
    name, client = service
    _ring_command(client, NEIGHBOUR[name], unique("ring"))


def test_ring_query(service):
    name, client = service
    neighbour = NEIGHBOUR[name]
    value = unique("ring")
    _ring_command(client, neighbour, value)

    response = client.get("/ring/query", params={"value": value})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target"] == neighbour
    assert body["type"] == TOYS[neighbour].query
    check_query_reply(neighbour, value, body["reply"])
