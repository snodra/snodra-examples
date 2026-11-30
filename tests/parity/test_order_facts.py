"""GET /scatter/order-facts (contracts/http.md, "The story"): every service answers for what it knows of an order."""

import pytest

from conftest import SERVICES, unique

pytestmark = pytest.mark.parity


def test_order_facts_of_an_unknown_order(service):
    _, client = service
    order = unique("ord")
    response = client.get("/scatter/order-facts", params={"orderId": order})
    assert response.status_code == 200, response.text
    answer = response.json()
    results = [p["result"] for p in answer["parts"] if p["result"]]
    assert set(SERVICES) <= {r["service"] for r in results}, answer  # every service that runs
    assert answer["failed"] == 0, answer
    assert all((r["orderId"], r["status"], r["facts"]) == (order, "UNKNOWN", []) for r in results), results
