"""The toy events the default processor saw (contracts/http.md, GET /events/seen)."""

from example_d.events import EVENTS_KEPT, EventsSeen
from example_d.messages import CoinFlipped, DiceRolled, GreetingDelivered, TextShouted


def test_events_are_filtered_by_type_and_by_any_string_value() -> None:
    seen = EventsSeen()
    seen.add(GreetingDelivered(id="g-1", name="Ada", at="2026-11-30T12:00:00Z"))
    seen.add(DiceRolled(player="Ada", value=4, at="2026-11-30T12:00:01Z"))
    seen.add(TextShouted(text="BOB", at="2026-11-30T12:00:02Z"))

    assert [e["type"] for e in seen.seen(None, "Ada")] == ["examples.GreetingDelivered", "examples.DiceRolled"]
    assert seen.seen("examples.DiceRolled", None) == [
        {"type": "examples.DiceRolled", "payload": {"player": "Ada", "value": 4, "at": "2026-11-30T12:00:01Z"}}
    ]
    assert seen.seen(None, "ada") == []  # case-sensitive
    assert len(seen.seen(None, "12:00:0")) == 3  # any string field, `at` included
    assert seen.seen("examples.CoinFlipped", None) == []


def test_only_the_newest_events_are_kept() -> None:
    seen = EventsSeen()
    for n in range(EVENTS_KEPT + 5):
        seen.add(CoinFlipped(caller=f"c{n}", side="heads", at="2026-11-30T12:00:00Z"))
    events = seen.seen(None, None)
    assert len(events) == EVENTS_KEPT
    assert events[0]["payload"]["caller"] == "c5"
    assert events[-1]["payload"]["caller"] == f"c{EVENTS_KEPT + 4}"
