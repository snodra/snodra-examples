"""GET /info (contracts/http.md): what the service is and how it stands with the hub."""

import re

import pytest

from conftest import NEIGHBOUR

pytestmark = pytest.mark.parity

LANGUAGE = {
    "example-a": "kotlin", "example-b": "rust", "example-c": "go", "example-d": "python", "example-e": "typescript",
}
LIBRARY = {
    "example-a": "com.damoreira.snodra:snodra-messaging",
    "example-b": "snodra-messaging",
    "example-c": "github.com/snodra/snodra-messaging-go",
    "example-d": "snodra-messaging",
    "example-e": "snodra-messaging",
}


def test_info(service):
    name, client = service
    response = client.get("/info")
    assert response.status_code == 200, response.text
    info = response.json()
    assert info["service"] == name
    assert info["language"] == LANGUAGE[name]
    assert info["library"] == LIBRARY[name]
    assert re.fullmatch(r"\d+\.\d+\.\d+", info["libraryVersion"]), info["libraryVersion"]
    assert isinstance(info["instance"], str) and info["instance"], info
    assert info["neighbour"] == NEIGHBOUR[name]
    assert info["rejection"] is None, info["rejection"]
    assert isinstance(info["throughHub"], bool), info
