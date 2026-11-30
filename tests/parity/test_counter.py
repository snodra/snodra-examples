"""GET /subscribe/counter, POST /counters/{name}/increment and GET /subscribe/open (contracts/http.md, "Shared
queries"): the subscription query `examples.WatchCounter`. Every instance of every service is a target of each
subscription, and opening and closing reach the targets asynchronously, so the open counts are polled."""

import time
from concurrent.futures import ThreadPoolExecutor, wait

import httpx
import pytest

from conftest import SERVICES, eventually, unique

pytestmark = pytest.mark.parity


def _subscribe(client, name: str, **params) -> httpx.Response:
    return client.get("/subscribe/counter", params={"name": name, **params})


def _own_open_counts(client, service: str) -> list[int]:
    response = client.get("/subscribe/open")
    assert response.status_code == 200, response.text
    counts = [entry["open"] for entry in response.json() if entry["service"] == service]
    assert counts, f"{service} is missing from /subscribe/open"
    return counts


def _assert_open(client, service: str) -> None:
    assert any(count >= 1 for count in _own_open_counts(client, service)), "no subscription open yet"


def _assert_closed(client, service: str) -> None:
    counts = _own_open_counts(client, service)
    assert all(count == 0 for count in counts), f"{service} still serves {counts} subscriptions"


def _increment(client, service: str, name: str, expected: int) -> None:
    response = client.post(f"/counters/{name}/increment")
    assert response.status_code == 200, response.text
    counter = response.json()
    assert (counter["service"], counter["name"], counter["value"]) == (service, name, expected), counter


def test_subscription_initial_and_updates(service):
    name, client = service
    counter = unique("counter")

    def subscribe() -> httpx.Response:
        # A client of its own: httpx clients are not shared between threads.
        with httpx.Client(base_url=SERVICES[name], timeout=30.0) as own:
            return _subscribe(own, counter, updates=2, timeoutMs=15000)

    # Every subscription targets every instance and a cancel reaches them later: wait until the subscriptions of the
    # earlier tests are gone, so that the open count below is this test's own.
    eventually(lambda: _assert_closed(client, name), timeout=30)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(subscribe)
        try:
            eventually(lambda: _assert_open(client, name), timeout=10)
            _increment(client, name, counter, 1)
            _increment(client, name, counter, 2)
        except BaseException:
            # Let the subscription end without its outcome masking this failure.
            wait([pending], timeout=30)
            raise
        response = pending.result(timeout=30)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["initial"]["name"] == counter, body
    assert body["initial"]["value"] == 0, body
    assert [(u["service"], u["name"], u["value"]) for u in body["updates"]] == [(name, counter, 1), (name, counter, 2)]
    assert body["complete"] is True, body


def test_subscription_times_out_with_partial_result(service):
    _, client = service
    counter = unique("counter")
    started = time.monotonic()
    response = _subscribe(client, counter, updates=5, timeoutMs=1500)
    elapsed = time.monotonic() - started

    assert elapsed < 5, f"answered after {elapsed:.1f} s"
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["initial"]["value"] == 0, body
    assert body["updates"] == [], body
    assert body["complete"] is False, body


def test_no_subscription_left_open(service):
    name, client = service
    # One subscription that completes (no updates asked for) and one that runs out of time: both are cancelled.
    response = _subscribe(client, unique("counter"), updates=0)
    assert response.status_code == 200, response.text
    assert response.json()["complete"] is True
    response = _subscribe(client, unique("counter"), updates=1, timeoutMs=1000)
    assert response.status_code == 200, response.text
    assert response.json()["complete"] is False

    eventually(lambda: _assert_closed(client, name), timeout=30)
