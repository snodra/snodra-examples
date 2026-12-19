"""GET /inventory and GET /scatter/inventory (contracts/http.md, "Shared queries"): `examples.Inventory`, served by
every service, as a point query and as a scatter-gather."""

import pytest

from conftest import NEIGHBOUR, SERVICES, eventually

pytestmark = pytest.mark.parity

# InventoryLevel.count is fixed per service (contracts/messages.md, examples.Inventory).
COUNT = {"example-a": 7, "example-b": 3, "example-c": 5, "example-d": 9, "example-e": 4}


def _check_level(level: dict, service: str) -> None:
    assert level["service"] == service, level
    assert isinstance(level["instance"], str) and level["instance"], level
    assert level["item"] == "widget", level
    assert level["count"] == COUNT[service], level
    assert level["answered"] >= 1, level


def test_inventory_point(service):
    _, client = service
    response = client.get("/inventory", params={"item": "widget"})
    assert response.status_code == 200, response.text
    level = response.json()
    assert level["service"] in NEIGHBOUR, level
    _check_level(level, level["service"])


def test_inventory_scatter(service):
    _, client = service

    def gather() -> dict:
        response = client.get("/scatter/inventory", params={"item": "widget"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["failed"] == 0 and body["timedOut"] == 0, body
        assert all(part["error"] is None and part["result"] is not None for part in body["parts"]), body
        assert {part["service"] for part in body["parts"]} == set(SERVICES), body
        return body

    body = eventually(gather)
    for part in body["parts"]:
        # A part's `instance` is the hub's instance id, which the library chooses: never asserted.
        _check_level(part["result"], part["service"])
