"""The built-in schedule (contracts/http.md, "GET /schedule"): each service sends its own traffic, a round after a wait
between EXAMPLES_SCHEDULE_MIN and EXAMPLES_SCHEDULE_MAX.

The tests of `TestScheduleOn` recreate the five services once, through `make up`, with a round every 2 to 3 seconds,
and put the sandbox back under `make quiet` afterwards. Every service consumes every service's audit notes, so the
`fail-` note of every sixth round parks a dead letter on every service: the letters of the schedule's notes (keyed
`<service>-<run>-r<round>`) that the run caused are discarded on every service once the schedule is off again; the
letters there were before are left alone."""

import re
import time

import httpx
import pytest

from conftest import SERVICES, eventually, through_hub, unique
from sandbox import compose, make
from toys import TOYS

pytestmark = pytest.mark.schedule

STEPS = [
    "story.command",
    "story.query",
    "toy.command",
    "toy.query",
    "ring.command",
    "ring.query",
    "inventory.scatter",
    "facts.scatter",
    "rows.stream",
    "counter.subscribe",
    "audit.note",
]

# Story types the rounds send across a hub from another service: example-a's fulfilment saga sends the first three to
# their owners, its GET /orders asks billing.GetInvoice, and every `facts.scatter` is a gather (contracts/http.md,
# "GET /schedule").
STORY_TYPES = ["stock.ReserveStock", "payments.AuthorizePayment", "shipping.CreateShipment", "billing.GetInvoice",
               "examples.OrderFacts"]

# What each service's round sends to its own types: its story command and point query, and its toy command and query.
# In the sandbox every command and query goes through a hub, a service's own types' too (EXAMPLES_THROUGH_HUB), so the
# hubs count them, with the owner among the senders.
OWN_TYPES = {
    "example-a": ["orders.PlaceOrder", "orders.GetOrder"],
    "example-b": ["stock.ReserveStock", "stock.GetStockLevel"],
    "example-c": ["payments.AuthorizePayment", "payments.GetPayment"],
    "example-d": ["shipping.CreateShipment", "shipping.GetShipment"],
    "example-e": ["billing.IssueInvoice", "billing.GetInvoice"],
}

FAST = {"EXAMPLES_SCHEDULE": "on", "EXAMPLES_SCHEDULE_MIN": "2s", "EXAMPLES_SCHEDULE_MAX": "3s"}
DEFAULTS = dict.fromkeys(FAST)  # unset: compose.yaml's defaults

# The key of a schedule's audit note: `<service>-<run>-r<round>`.
SCHEDULE_KEY = re.compile(r"example-[a-e]-[0-9a-f]{6}-r[0-9]+")

# After `make quiet`, a note published just before may still be retried and parked: how long the cleanup keeps looking.
SETTLE = 20.0


def _schedule(url: str) -> dict:
    response = httpx.get(f"{url}/schedule", timeout=10.0)
    assert response.status_code == 200, response.text
    return response.json()


def _schedule_letters(client) -> list[dict]:
    response = client.get("/audit/dead-letters", params={"processor": "audit", "limit": 1000})
    assert response.status_code == 200, response.text
    return [letter for letter in response.json() if letter["key"] and SCHEDULE_KEY.fullmatch(letter["key"])]


def _letter_ids() -> dict[str, set[str]]:
    ids = {}
    for name, url in SERVICES.items():
        with httpx.Client(base_url=url, timeout=30.0) as client:
            ids[name] = {letter["id"] for letter in _schedule_letters(client)}
    return ids


def _discard_schedule_letters(keep: dict[str, set[str]]) -> int:
    """Discards the letters of the schedule's notes on every service, except the ids in `keep` (by service): those
    were there before the run; how many were discarded."""
    found = 0
    for name, url in SERVICES.items():
        with httpx.Client(base_url=url, timeout=30.0) as client:
            for letter in _schedule_letters(client):
                if letter["id"] in keep.get(name, set()):
                    continue
                found += 1
                response = client.delete(f"/audit/dead-letters/{letter['id']}")
                assert response.status_code in (200, 404), response.text
    return found


def _grows(hub, hub2, types: list[str]) -> None:
    """The requests of every one of `types` grow over 6 seconds, summed over both hubs."""

    def counts() -> dict[str, int]:
        totals = dict.fromkeys(types, 0)
        for h in (hub, hub2):
            for entry in h.types():
                if entry["type"] in totals:
                    totals[entry["type"]] += entry["traffic"]["count"]
        return totals

    def grows() -> None:
        first = counts()
        time.sleep(6)
        second = counts()
        stalled = {t: (first[t], second[t]) for t in types if second[t] <= first[t]}
        assert not stalled, f"requests (before, after 6 s) that did not grow: {stalled}"

    eventually(grows, timeout=40, interval=0)


@pytest.fixture(scope="class")
def fast_schedule():
    """The five services with a round every 2 to 3 seconds; the schedule's letters there were before, by service."""
    before = _letter_ids()
    make("up", **FAST)
    try:
        yield before
    finally:
        make("quiet", **DEFAULTS)
        settled, limit = time.monotonic() + SETTLE, time.monotonic() + 3 * SETTLE
        while (_discard_schedule_letters(before) or time.monotonic() < settled) and time.monotonic() < limit:
            time.sleep(5)


class TestScheduleOn:
    def test_schedule_reports_rounds(self, fast_schedule):
        def ran() -> None:
            problems = []
            for name, url in SERVICES.items():
                schedule = _schedule(url)
                last = schedule["last"]
                if (schedule["enabled"], schedule["min"], schedule["max"]) != (True, "2s", "3s"):
                    problems.append(f"{name}: {schedule}")
                elif schedule["rounds"] < 2 or last is None or last["outcome"] != "ok":
                    problems.append(f"{name}: rounds {schedule['rounds']}, last {last}")
                elif [step["step"] for step in last["steps"]] != STEPS or last["round"] != schedule["rounds"]:
                    problems.append(f"{name}: last {last}")
            assert not problems, "\n".join(problems)

        eventually(ran, timeout=30, interval=1)

    def test_schedule_traffic_reaches_the_hub(self, fast_schedule, hub, hub2):
        # Each toy command crosses the hub as its owner's predecessor's ring.command. A service spreads its requests
        # over both hubs, and a hub counts over a sliding window (it drops its oldest slot every 30 s), so the counts
        # are summed over both hubs and a pair of reads that a slot's end spoils is read again.
        _grows(hub, hub2, [TOYS[name].command for name in SERVICES])

    def test_schedule_walks_the_order_outcomes(self, fast_schedule):
        # example-a's order of round r ends by r % 7: 1 and 6 complete one, 2 runs one out of stock, 3 has one
        # declined, 4 completes with the poll partner, 5 ends on the payment deadline, 0 is never invoiced and is
        # cancelled SHIPMENT_CANCELLED / NOT_INVOICED.
        def walked() -> None:
            response = httpx.get(f"{SERVICES['example-a']}/orders", params={"prefix": "example-a-"}, timeout=30.0)
            assert response.status_code == 200, response.text
            orders = response.json()["items"]
            seen = {(o["status"], o["reason"], o["detail"]) for o in orders}
            assert {
                ("COMPLETED", "", ""),
                ("CANCELLED", "OUT_OF_STOCK", "stock.ReserveStock: FAILED"),
                ("CANCELLED", "PAYMENT_DECLINED", "DECLINED"),
                ("CANCELLED", "SHIPMENT_CANCELLED", "NOT_INVOICED"),
            } <= seen, seen

        eventually(walked, timeout=120, interval=2)

    def test_schedule_story_traffic_reaches_the_hub(self, fast_schedule, hub, hub2):
        # As test_schedule_traffic_reaches_the_hub: the story's commands cross the hub from example-a's fulfilment
        # saga, and every order-facts gather crosses it.
        _grows(hub, hub2, STORY_TYPES)

    def test_schedule_own_types_cross_the_hub(self, fast_schedule, hub, hub2):
        # A service's requests to its own types go through a hub too: their counts grow, and the owner is a sender.
        if not through_hub():
            pytest.skip("EXAMPLES_THROUGH_HUB=false: a service's own commands and point queries are answered in-process")
        own = {name: OWN_TYPES[name] + [TOYS[name].command, TOYS[name].query] for name in SERVICES}
        _grows(hub, hub2, [t for types in own.values() for t in types])

        def sent_by_their_owner() -> None:
            senders: dict[str, set[str]] = {}
            for h in (hub, hub2):
                for entry in h.types():
                    senders.setdefault(entry["type"], set()).update(entry["senders"])
            lacking = {t: sorted(senders.get(t, ())) for name, types in own.items() for t in types
                       if name not in senders.get(t, ())}
            assert not lacking, f"types whose owner is not among the senders: {lacking}"

        eventually(sent_by_their_owner, timeout=30, interval=1)

    def test_schedule_parks_a_dead_letter(self, fast_schedule):
        before = fast_schedule

        def parked() -> None:
            missing = []
            for name, url in SERVICES.items():
                with httpx.Client(base_url=url, timeout=30.0) as client:
                    response = client.get("/audit/dead-letters/count", params={"processor": "audit"})
                    assert response.status_code == 200, response.text
                    new = [letter for letter in _schedule_letters(client) if letter["id"] not in before[name]]
                    if response.json()["count"] < 1 or not new:
                        missing.append(name)
            assert not missing, f"no new letter of the schedule's notes on {missing}"

        try:
            eventually(parked, timeout=60, interval=2)
        finally:
            _discard_schedule_letters(before)

    @pytest.mark.disruptive
    def test_round_survives_a_stopped_neighbour(self, fast_schedule):
        url = SERVICES["example-a"]

        def last_failed_on_the_ring() -> int:
            schedule = _schedule(url)
            last = schedule["last"]
            assert last is not None and last["outcome"] == "failed", last
            steps = {step["step"]: step for step in last["steps"]}
            assert not steps["ring.command"]["ok"] and steps["toy.command"]["ok"], last
            return schedule["rounds"]

        def rounds_beyond(rounds: int) -> None:
            assert _schedule(url)["rounds"] > rounds

        def last_ok() -> None:
            last = _schedule(url)["last"]
            assert last is not None and last["outcome"] == "ok", last

        def ring_has_no_handler() -> None:
            response = httpx.post(f"{url}/ring/command", json={"value": unique("ring")}, timeout=30.0)
            assert response.status_code == 503, response.text
            assert response.json()["error"] == "NO_HANDLER", response.text

        # `start` brings back the same container, with the fast schedule it was created with.
        compose("stop", "example-b")
        try:
            eventually(ring_has_no_handler, timeout=30, interval=0.5)
            rounds = eventually(last_failed_on_the_ring, timeout=30, interval=0.5)
            eventually(lambda: rounds_beyond(rounds), timeout=15, interval=0.5)
        finally:
            compose("start", "example-b")
        eventually(last_ok, timeout=60, interval=1)


@pytest.fixture
def quiet_sandbox():
    make("quiet", **DEFAULTS)


def test_quiet_means_no_rounds(quiet_sandbox):
    time.sleep(5)
    for name, url in SERVICES.items():
        schedule = _schedule(url)
        assert (schedule["enabled"], schedule["rounds"], schedule["last"]) == (False, 0, None), f"{name}: {schedule}"
