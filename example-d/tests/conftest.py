"""What the unit tests share: an app on the library's in-memory stores, never connected to a hub."""

import pytest
import snodra


@pytest.fixture
def store() -> snodra.MemoryStore:
    return snodra.MemoryStore()


@pytest.fixture
def app(store: snodra.MemoryStore) -> snodra.App:
    """An app that is never started: a command or a query of its own type is answered in-process, before `start`."""
    settings = snodra.Settings(service_name="example-d", hub_address=("localhost:1",))
    return snodra.App(settings, store=store, event_store=snodra.MemoryEventStore())


async def pending_events(store: snodra.MemoryStore) -> list[snodra.OutboxEntry]:
    """The events waiting in the outbox (claimed for the test, so a second call returns none of them)."""
    return await store.outbox.claim("test", 60.0, 100)
