"""The shared queries (contracts/messages.md, "Shared queries"), which all four services serve, and their caller side
(contracts/http.md, "Shared queries"):

- ``examples.Inventory`` (``query_handler(shared=True)``): ``GET /inventory`` sends it as a point query,
  ``GET /scatter/inventory`` as a scatter-gather (``gather``) to every live instance of every service;
- ``examples.Rows`` (``stream_handler(shared=True)``): ``GET /stream/rows`` streams it (``stream``) from one instance;
- ``examples.WatchCounter`` (``subscription_handler(shared=True)``) on in-memory counters: ``GET /subscribe/counter``
  subscribes (``subscribe``), ``POST /counters/{name}/increment`` adds one to this instance's counter and emits it;
- ``examples.OpenSubscriptions`` (``query_handler(shared=True)``): ``GET /subscribe/open`` gathers it.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import asdict
from itertools import count
from typing import Any, Protocol

import snodra
from fastapi import APIRouter, Request

from example_d.http import ApiError, code_name, params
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
    """Registers the four shared queries' handlers, all four shared."""

    @app.query_handler(shared=True)
    async def inventory(query: Inventory) -> InventoryLevel:
        return await shared.inventory(query)

    @app.stream_handler(shared=True)
    async def rows(query: Rows) -> AsyncIterator[Row]:
        async for row in shared.rows(query):
            yield row

    @app.subscription_handler(update=CounterChanged, shared=True)
    async def watch_counter(query: WatchCounter) -> Counter:
        return await shared.counter_initial(query)

    @app.query_handler(shared=True)
    async def open_subscriptions(query: OpenSubscriptions) -> SubscriptionCount:
        return await shared.open_subscriptions(query)

    shared.updates = watch_counter
    shared.served = lambda: app.subscriptions_served


def _part(part: snodra.Part[InventoryLevel]) -> dict[str, Any]:
    """A part of ``GET /scatter/inventory``: what the hub says about the target, then its result or its error. A part
    that failed at its target has the target's code; one whose answer could not be read has none."""
    view: dict[str, Any] = {"service": part.service, "instance": part.instance, "result": None, "error": None}
    if part.error is None and part.value is not None:
        view["result"] = asdict(part.value)
    elif isinstance(part.error, snodra.HubError):
        view["error"] = {"code": code_name(part.error.code), "message": part.error.message}
    else:
        view["error"] = {"code": "ERROR_CODE_UNSPECIFIED", "message": str(part.error)}
    return view


async def scatter(app: snodra.App, item: str, max_results: int) -> dict[str, Any]:
    """``examples.Inventory`` for ``item`` as a scatter-gather: ``GET /scatter/inventory``, and the built-in
    schedule."""
    gathered = await app.gather(Inventory(item=item), InventoryLevel, max_results=max_results, timeout=GATHER_DEADLINE)
    if gathered.targets == 0 and not gathered.parts:
        raise snodra.HubError(snodra.ErrorCode.NO_HANDLER, "no instance serves examples.Inventory")
    return {
        "parts": [_part(part) for part in gathered.parts],
        "failed": gathered.failed,
        "timedOut": gathered.timed_out,
    }


async def collect_rows(
    app: snodra.App, count_: int, credit: int, max_results: int = 0, take: int = 0, fail_at: int = 0
) -> dict[str, Any]:
    """Streams ``examples.Rows`` from one instance and collects it: ``GET /stream/rows``, and the built-in schedule."""
    rows: list[dict[str, Any]] = []
    stream = app.stream(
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


async def watch_counter(
    app: snodra.App, name: str, wanted: int, wait: float, opened: Callable[[], object] = lambda: None
) -> dict[str, Any]:
    """Subscribes to the counter ``name``, calls ``opened`` once the initial result is in (the subscription is open),
    collects up to ``wanted`` updates within ``wait`` seconds, and closes the subscription in every case:
    ``GET /subscribe/counter``, and the built-in schedule. ``wait`` is also the subscription's timeout."""
    updates: list[dict[str, Any]] = []
    # Leaving the block, however it is left, cancels the subscription at the hub.
    async with app.subscribe(WatchCounter(name=name), Counter, CounterChanged, timeout=wait) as subscription:
        initial = asdict(subscription.initial)
        opened()
        if wanted > 0:
            try:
                async with asyncio.timeout(wait):
                    async for update in subscription:
                        updates.append(asdict(update))
                        if len(updates) >= wanted:
                            break
            except TimeoutError:
                pass  # the wait ran out: complete is false
    return {"initial": initial, "updates": updates, "complete": len(updates) == wanted}


def shared_routes(app: snodra.App, shared: Shared) -> APIRouter:
    router = APIRouter()

    @router.get("/inventory")
    async def point_inventory(request: Request) -> dict[str, Any]:
        item = params(request).text("item", "widget")
        return asdict(await app.query(Inventory(item=item), InventoryLevel))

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
        wanted = p.integer("updates", 1, 0)
        timeout = p.integer("timeoutMs", 10_000, 1) / 1000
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
        gathered = await app.gather(OpenSubscriptions(scope="all"), SubscriptionCount, timeout=GATHER_DEADLINE)
        return [asdict(part.value) for part in gathered.parts if part.error is None and part.value is not None]

    return router
