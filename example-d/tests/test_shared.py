"""The shared queries' handlers (contracts/messages.md, "Shared queries"), called as plain functions."""

import pytest
import snodra

from example_d.messages import (
    Counter,
    CounterChanged,
    Inventory,
    OpenSubscriptions,
    Row,
    Rows,
    SubscriptionCount,
    WatchCounter,
)
from example_d.shared import INVENTORY_COUNT, Shared


async def test_inventory_answers_with_service_and_instance() -> None:
    shared = Shared("example-d", "host-1")

    first = await shared.inventory(Inventory(item="widget"))
    second = await shared.inventory(Inventory(item="bolt"))

    assert INVENTORY_COUNT == 9
    assert (first.service, first.instance, first.item, first.count, first.answered) == (
        "example-d",
        "host-1",
        "widget",
        9,
        1,
    )
    assert (second.item, second.answered) == ("bolt", 2)


async def test_rows_streams_count_and_fails_at_row() -> None:
    shared = Shared("example-d", "host-1")

    rows = [row async for row in shared.rows(Rows(count=3, fail_at=0))]
    assert rows == [Row("example-d", "host-1", 1), Row("example-d", "host-1", 2), Row("example-d", "host-1", 3)]
    assert [row async for row in shared.rows(Rows(count=0, fail_at=0))] == []

    streamed: list[Row] = []
    with pytest.raises(snodra.HandlerError, match="Rows failed at row 3"):
        async for row in shared.rows(Rows(count=10, fail_at=3)):
            streamed.append(row)
    assert [row.n for row in streamed] == [1, 2]


class _Emitter:
    """Records what the shared side hands to the open subscriptions (snodra.Updates.emit)."""

    def __init__(self, open_names: list[str]) -> None:
        self.open = [WatchCounter(name=name) for name in open_names]
        self.emitted: list[CounterChanged] = []

    def emit(self, match, update: CounterChanged) -> int:
        reached = sum(1 for query in self.open if match(query))
        if reached:
            self.emitted.append(update)
        return reached


async def test_counter_subscription_emits_increment() -> None:
    shared = Shared("example-d", "host-1")
    emitter = _Emitter(["visits", "other"])
    shared.updates = emitter

    assert await shared.counter_initial(WatchCounter(name="visits")) == Counter("example-d", "host-1", "visits", 0)
    assert shared.increment("visits") == Counter("example-d", "host-1", "visits", 1)
    assert shared.increment("visits") == Counter("example-d", "host-1", "visits", 2)
    shared.increment("unwatched")

    assert emitter.emitted == [
        CounterChanged("example-d", "host-1", "visits", 1),
        CounterChanged("example-d", "host-1", "visits", 2),
    ]
    assert await shared.counter_initial(WatchCounter(name="visits")) == Counter("example-d", "host-1", "visits", 2)


async def test_open_subscriptions_counts_what_the_instance_serves() -> None:
    shared = Shared("example-d", "host-1")
    assert await shared.open_subscriptions(OpenSubscriptions(scope="all")) == SubscriptionCount(
        "example-d", "host-1", 0
    )
    shared.served = lambda: 3
    assert (await shared.open_subscriptions(OpenSubscriptions(scope="all"))).open == 3
