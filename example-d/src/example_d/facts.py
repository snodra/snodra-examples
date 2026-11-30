"""The order facts (contracts/messages.md, examples.OrderFacts; contracts/http.md, GET /scatter/order-facts): the
shared query every service serves, answered from this instance's shipments (the status of the order's last shipment
and the shipping events published for the order), and the scatter-gather that asks every instance of every service.
"""

from typing import Any

import snodra
from fastapi import APIRouter, Request

from example_d.http import params
from example_d.shared import gather_view
from example_d.shipments import Shipments
from example_d.story_messages import OrderFacts, OrderFactsAnswer


class OrderFactsOf:
    """The handler's answer for this instance: what it knows of the order."""

    def __init__(self, service: str, instance: str, shipments: Shipments) -> None:
        self._service = service
        self._instance = instance
        self._shipments = shipments

    async def __call__(self, query: OrderFacts) -> OrderFactsAnswer:
        status, facts = self._shipments.facts(query.order_id)
        return OrderFactsAnswer(
            service=self._service, instance=self._instance, order_id=query.order_id, status=status, facts=facts
        )


def register_facts(app: snodra.App, service: str, instance: str, shipments: Shipments) -> None:
    """Registers the shared query's handler."""
    answer = OrderFactsOf(service, instance, shipments)

    @app.query_handler(shared=True)
    async def order_facts(query: OrderFacts) -> OrderFactsAnswer:
        return await answer(query)


async def order_facts(app: snodra.App, order_id: str) -> dict[str, Any]:
    """Asks every live instance of every service what it knows of the order, within the gather's 3 seconds:
    ``GET /scatter/order-facts``, and the built-in schedule."""
    return await gather_view(app, OrderFacts(order_id=order_id), OrderFactsAnswer)


def facts_routes(app: snodra.App) -> APIRouter:
    router = APIRouter()

    @router.get("/scatter/order-facts")
    async def scatter_order_facts(request: Request) -> dict[str, Any]:
        """A missing or blank ``orderId`` is a 400."""
        return await order_facts(app, params(request).text("orderId", None))

    return router
