"""The shared queries (contracts/messages.md, "Shared queries"), which all five services serve, and their caller side
(contracts/http.md, "Shared queries"):

- ``examples.Inventory`` (``query_handler(shared=True)``): ``GET /inventory`` sends it as a point query,
  ``GET /scatter/inventory`` as a scatter-gather (``gather``) to every live instance of every service;
- ``examples.Rows`` (``streaming_query_handler(shared=True)``): ``GET /stream/rows`` streams it (``stream``) from
  one instance;
- ``examples.WatchCounter`` (``subscription_query_handler(shared=True)``) on in-memory counters:
  ``GET /subscribe/counter``
  subscribes (``subscribe``), ``POST /counters/{name}/increment`` adds one to this instance's counter and emits it;
- ``examples.OpenSubscriptions`` (``query_handler(shared=True)``): ``GET /subscribe/open`` gathers it.

The scatter-gather, the list and the watch are written once (:func:`gather_view`, :func:`collect_list`,
:func:`watch`), for these queries and for the story's (``examples.OrderFacts``, the shipments' list and watch).
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import asdict
from itertools import count
from typing import Any, Protocol

import snodra
from fastapi import APIRouter, Request

from example_d.http import ApiError, Params, code_name, params, wire
from example_d.messages import (
    Counter,
    CounterChanged,
    Inventory,
    InventoryLevel,
    OpenSubscriptions,
    Row,
    Rows,
    SubscriptionCount,
    WatchCounter,
)

INVENTORY_COUNT = 9
"""example-d's fixed ``InventoryLevel.count``."""
GATHER_DEADLINE = 3.0
"""The deadline of a whole scatter-gather, in seconds."""
STREAM_IDLE_TIMEOUT = 5.0
"""The stream's idle timeout: the hub ends it with ``TIMEOUT`` when no row arrives within it."""


class Emitter(Protocol):
    """What hands a counter's change to the subscriptions this instance serves: :class:`snodra.Updates`."""

    def emit(self, match: Callable[[WatchCounter], bool], update: CounterChanged) -> int: ...


class Shared:
    """This instance's side of the shared queries."""

    def __init__(self, service: str, instance: str) -> None:
        self.service = service
        self.instance = instance
        self._answered = count(1)
        self._counters: dict[str, int] = {}
        self.updates: Emitter | None = None
        """Reaches the open ``WatchCounter`` subscriptions (set by :func:`register_shared`)."""
        self.served: Callable[[], int] = lambda: 0
        """How many subscriptions this instance serves now (set by :func:`register_shared`)."""

    async def inventory(self, query: Inventory) -> InventoryLevel:
        return InventoryLevel(
            service=self.service,
            instance=self.instance,
            item=query.item,
            count=INVENTORY_COUNT,
            answered=next(self._answered),
        )

    async def rows(self, query: Rows) -> AsyncIterator[Row]:
        """The rows ``1..count``, one at a time (each waits for the caller's credit). With ``fail_at > 0`` it fails on
        reaching that row: ``HANDLER_ERROR`` "Rows failed at row <n>"."""
        for n in range(1, query.count + 1):
            if query.fail_at > 0 and n == query.fail_at:
                raise snodra.HandlerError(f"Rows failed at row {n}")
            yield Row(service=self.service, instance=self.instance, n=n)

    async def counter_initial(self, query: WatchCounter) -> Counter:
        """The initial result of a ``WatchCounter`` subscription: this instance's counter (0 for a name nobody
        incremented)."""
        return Counter(self.service, self.instance, query.name, self._counters.get(query.name, 0))

    def increment(self, name: str) -> Counter:
        """Adds one to this instance's counter ``name`` and emits the change to every subscription of that name it
        serves. It runs on the event loop without awaiting, so the increments of one counter are emitted in the order
        of their values."""
        value = self._counters.get(name, 0) + 1
        self._counters[name] = value
        if self.updates is not None:
            self.updates.emit(
                lambda query: query.name == name, CounterChanged(self.service, self.instance, name, value)
            )
        return Counter(self.service, self.instance, name, value)

    async def open_subscriptions(self, _: OpenSubscriptions) -> SubscriptionCount:
        return SubscriptionCount(service=self.service, instance=self.instance, open=self.served())


def register_shared(app: snodra.App, shared: Shared) -> None:
    """Registers the four shared queries' handlers, all shared."""

    @app.query_handler(shared=True)
    async def inventory(query: Inventory) -> InventoryLevel:
        return await shared.inventory(query)

    @app.streaming_query_handler(shared=True)
    async def rows(query: Rows) -> AsyncIterator[Row]:
        async for row in shared.rows(query):
            yield row

    @app.subscription_query_handler(update=CounterChanged, shared=True)
    async def watch_counter(query: WatchCounter) -> Counter:
        return await shared.counter_initial(query)

    @app.query_handler(shared=True)
    async def open_subscriptions(query: OpenSubscriptions) -> SubscriptionCount:
        return await shared.open_subscriptions(query)

    shared.updates = watch_counter
    shared.served = lambda: app.subscriptions_served


def _part(part: snodra.Part[Any]) -> dict[str, Any]:
    """A part of a scatter-gather's answer: what the hub says about the target, then its result as the handler wrote it
    or its error. A part that failed at its target has the target's code; one whose answer could not be read has
    none."""
    view: dict[str, Any] = {"service": part.service, "instance": part.instance, "result": None, "error": None}
    if part.error is None and part.value is not None:
        view["result"] = wire(part.value)
    elif isinstance(part.error, snodra.HubError):
        view["error"] = {"code": code_name(part.error.code), "message": part.error.message}
    else:
        view["error"] = {"code": "ERROR_CODE_UNSPECIFIED", "message": str(part.error)}
    return view


async def gather_view[R](app: snodra.App, query: object, result: type[R], max_results: int = 0) -> dict[str, Any]:
    """``query`` as a scatter-gather to every live instance of every service that serves it, within
    :data:`GATHER_DEADLINE`: ``{"parts", "failed", "timedOut"}``; a gather with no target at all is the hub's
    ``NO_HANDLER``."""
    gathered = await app.queries.scatter_gather(query, result, max_results=max_results, timeout=GATHER_DEADLINE)
    if gathered.targets == 0 and not gathered.parts:
        raise snodra.HubError(snodra.ErrorCode.NO_HANDLER, f"no instance serves {type(query).__name__}")
    return {
        "parts": [_part(part) for part in gathered.parts],
        "failed": gathered.failed,
        "timedOut": gathered.timed_out,
    }


async def scatter(app: snodra.App, item: str, max_results: int) -> dict[str, Any]:
    """``examples.Inventory`` for ``item`` as a scatter-gather: ``GET /scatter/inventory``, and the built-in
    schedule."""
    return await gather_view(app, Inventory(item=item), InventoryLevel, max_results)


async def collect_rows(
    app: snodra.App, count_: int, credit: int, max_results: int = 0, take: int = 0, fail_at: int = 0
) -> dict[str, Any]:
    """Streams ``examples.Rows`` from one instance and collects it: ``GET /stream/rows``, and the built-in schedule."""
    rows: list[dict[str, Any]] = []
    stream = app.queries.stream(
        Rows(count=count_, fail_at=fail_at),
        Row,
        initial_credit=credit,
        max_results=max_results,
        timeout=STREAM_IDLE_TIMEOUT,
    )
    # Leaving the block before the end (take) cancels the stream at the hub, which cancels the handler.
    async with stream as items:
        async for row in items:
            rows.append(asdict(row))
            if take > 0 and len(rows) >= take:
                break
    return {"rows": rows, "count": len(rows), "service": rows[0]["service"] if rows else None}


async def collect_list[T](app: snodra.App, query: object, item: type[T], take: int, credit: int) -> dict[str, Any]:
    """Streams ``query`` from one instance and collects the items, as the library writes them: ``{"items", "count"}``.
    ``take`` above 0 stops after that many and cancels the stream (a normal end)."""
    items: list[Any] = []
    async with app.queries.stream(query, item, initial_credit=credit, timeout=STREAM_IDLE_TIMEOUT) as stream:
        async for value in stream:
            items.append(wire(value))
            if take > 0 and len(items) >= take:
                break
    return {"items": items, "count": len(items)}


async def watch[I, U](
    app: snodra.App,
    query: object,
    initial: type[I],
    update: type[U],
    wanted: int,
    wait: float,
    opened: Callable[[], object] = lambda: None,
) -> dict[str, Any]:
    """Subscribes to ``query``, calls ``opened`` once the initial result is in (the subscription is open), collects up
    to ``wanted`` updates within ``wait`` seconds, and closes the subscription in every case. ``wait`` is also the
    subscription's timeout. The results are written as the library writes them."""
    updates: list[Any] = []
    # Leaving the block, however it is left, cancels the subscription at the hub.
    async with app.queries.subscribe(query, initial, update, timeout=wait) as subscription:
        first = wire(subscription.initial)
        opened()
        if wanted > 0:
            try:
                async with asyncio.timeout(wait):
                    async for value in subscription:
                        updates.append(wire(value))
                        if len(updates) >= wanted:
                            break
            except TimeoutError:
                pass  # the wait ran out: complete is false
    return {"initial": first, "updates": updates, "complete": len(updates) == wanted}


async def watch_counter(
    app: snodra.App, name: str, wanted: int, wait: float, opened: Callable[[], object] = lambda: None
) -> dict[str, Any]:
    """The counter ``name`` watched (:func:`watch`): ``GET /subscribe/counter``, and the built-in schedule."""
    return await watch(app, WatchCounter(name=name), Counter, CounterChanged, wanted, wait, opened)


def watch_params(p: Params) -> tuple[int, float]:
    """The parameters of a watch, as ``/subscribe/counter`` reads them: how many updates (``updates``, default 1) and
    the wait in seconds (``timeoutMs``, default 10 000)."""
    return p.integer("updates", 1, 0), p.integer("timeoutMs", 10_000, 1) / 1000


def shared_routes(app: snodra.App, shared: Shared) -> APIRouter:
    router = APIRouter()

    @router.get("/inventory")
    async def point_inventory(request: Request) -> dict[str, Any]:
        item = params(request).text("item", "widget")
        return asdict(await app.queries.send(Inventory(item=item), InventoryLevel))

    @router.get("/scatter/inventory")
    async def scatter_inventory(request: Request) -> dict[str, Any]:
        p = params(request)
        return await scatter(app, p.text("item", "widget"), p.integer("maxResults", 0, 0))

    @router.get("/stream/rows")
    async def stream_rows(request: Request) -> dict[str, Any]:
        p = params(request)
        count_ = p.integer("count", 10, 0)
        credit = p.integer("credit", 64, 1)
        max_results = p.integer("maxResults", 0, 0)
        take = p.integer("take", 0, 0)
        fail_at = p.integer("failAt", 0, 0)
        return await collect_rows(app, count_, credit, max_results, take, fail_at)

    @router.get("/subscribe/counter")
    async def subscribe_counter(request: Request) -> dict[str, Any]:
        """Subscribes to the counter ``name``, collects the initial result and up to ``updates`` updates, and closes
        the subscription in every case. ``timeoutMs`` bounds the initial result and, separately, the wait for the
        updates."""
        p = params(request)
        name = p.text("name", None)
        wanted, timeout = watch_params(p)
        return await watch_counter(app, name, wanted, timeout)

    @router.post("/counters/{name}/increment")
    async def increment_counter(name: str) -> dict[str, Any]:
        if not name.strip():
            raise ApiError.bad_request("name must not be blank")
        return asdict(shared.increment(name))

    @router.get("/subscribe/open")
    async def subscribe_open() -> list[dict[str, Any]]:
        """The subscriptions every instance serves now: one ``SubscriptionCount`` per instance that answered in
        time."""
        gathered = await app.queries.scatter_gather(
            OpenSubscriptions(scope="all"), SubscriptionCount, timeout=GATHER_DEADLINE
        )
        return [asdict(part.value) for part in gathered.parts if part.error is None and part.value is not None]

    return router
