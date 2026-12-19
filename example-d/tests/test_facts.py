"""The order facts (contracts/messages.md, examples.OrderFacts; contracts/http.md, GET /scatter/order-facts)."""

import json

import pytest
import snodra
from fastapi.testclient import TestClient

from example_d.facts import OrderFactsOf, facts_routes
from example_d.http import build_http
from example_d.shipments import DISPATCHED, Shipments
from example_d.story_messages import CreateShipment, Fact, OrderFacts, OrderFactsAnswer


async def test_the_answer_is_the_shipments_view_of_the_order() -> None:
    shipments = Shipments()
    answer = OrderFactsOf("example-d", "host-1", shipments)

    assert await answer(OrderFacts(order_id="ord-1")) == OrderFactsAnswer(
        service="example-d", instance="host-1", order_id="ord-1", status="UNKNOWN", facts=[]
    )

    _, created = shipments.create(
        CreateShipment(shipment_id="ship-ord-1", order_id="ord-1", customer="ada", sku="mug", quantity=1)
    )
    at = shipments.settle("ship-ord-1", DISPATCHED)
    reply = await answer(OrderFacts(order_id="ord-1"))
    assert reply == OrderFactsAnswer(
        service="example-d",
        instance="host-1",
        order_id="ord-1",
        status=DISPATCHED,
        facts=[Fact(type="shipping.ShipmentCreated", at=created.at), Fact(type="shipping.ShipmentDispatched", at=at)],
    )

    # On the wire, as the contract writes it, and read back.
    codec = snodra.JsonCodec()
    wire = json.loads(codec.encode(reply))
    assert wire == {
        "service": "example-d",
        "instance": "host-1",
        "orderId": "ord-1",
        "status": "DISPATCHED",
        "facts": [
            {"type": "shipping.ShipmentCreated", "at": created.at},
            {"type": "shipping.ShipmentDispatched", "at": at},
        ],
    }
    assert codec.decode(codec.encode(reply), OrderFactsAnswer) == reply


@pytest.mark.parametrize("query", ["", "?orderId=", "?orderId=%20"])
def test_a_missing_or_blank_order_is_a_400(query: str) -> None:
    app = snodra.App(snodra.Settings(service_name="example-d", hub_address=("localhost:1",)))
    with TestClient(build_http(lambda: {}, [facts_routes(app)])) as client:
        response = client.get(f"/scatter/order-facts{query}")
    assert (response.status_code, response.json()["error"]) == (400, "BAD_REQUEST")
