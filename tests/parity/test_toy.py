"""POST /toy/command and GET /toy/query (contracts/http.md, "The ring and the toy"): the service's own toy, sent to
itself (through a hub in the sandbox)."""

import pytest

from conftest import unique
from toys import TOYS, check_command_reply, check_query_reply

pytestmark = pytest.mark.parity


def test_toy_command_and_query(service):
    name, client = service
    toy = TOYS[name]
    value = unique("toy")

    response = client.post("/toy/command", json={"value": value})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target"] == name
    assert body["type"] == toy.command
    check_command_reply(name, value, body["reply"])

    response = client.get("/toy/query", params={"value": value})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target"] == name
    assert body["type"] == toy.query
    check_query_reply(name, value, body["reply"])
