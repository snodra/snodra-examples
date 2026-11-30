"""The sandbox's infrastructure: both hubs answer and the event browser is connected."""

from conftest import eventually

EVENT_BROWSER = "snodra-event-browser"


def _assert_registered(hub, name):
    names = [s["serviceName"] for s in hub.services()]
    assert name in names, f"{name} is not registered on {hub.base_url}; registered: {names}"


def test_both_hubs_answer(hub, hub2):
    assert isinstance(hub.services(), list)
    assert isinstance(hub2.services(), list)


def test_event_browser_is_registered(hub):
    eventually(lambda: _assert_registered(hub, EVENT_BROWSER))
