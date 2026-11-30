"""GET /stream/rows (contracts/http.md, "Shared queries"): the streaming query `examples.Rows`, from one instance of any
service, its credit window, a cancel by the collector and a failing row."""

import pytest

from conftest import NEIGHBOUR, SERVICES, eventually

pytestmark = pytest.mark.parity


def _rows(client, **params) -> dict:
    response = client.get("/stream/rows", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _check_rows(body: dict, n: int) -> None:
    rows = body["rows"]
    assert body["count"] == n == len(rows), {k: body[k] for k in ("count", "service")}
    assert [row["n"] for row in rows] == list(range(1, n + 1))
    assert {row["service"] for row in rows} == {body["service"]}
    assert body["service"] in NEIGHBOUR, body["service"]
    assert len({row["instance"] for row in rows}) == 1, "the rows come from more than one instance"


def test_rows_stream_all(service):
    _, client = service
    _check_rows(_rows(client, count=1000, credit=8), 1000)


def _assert_nothing_in_flight(hub) -> None:
    # The hub has no per-type view of the requests in flight; its topology counts them per instance. In the quiet
    # sandbox nothing else is in flight on the example services once the stream is gone.
    for name in SERVICES:
        instances = hub.instances(name)
        assert instances, f"{name} is not registered on {hub.base_url}"
        for instance in instances:
            busy = {k: instance[k] for k in ("inFlightAsHandler", "inFlightAsSender") if instance[k]}
            assert not busy, f"{name} {instance['instanceId']} on {hub.base_url} still has {busy}"


def test_rows_take_cancels(service, hub, hub2):
    _, client = service
    _check_rows(_rows(client, count=1000, credit=8, take=50), 50)
    for h in (hub, hub2):
        eventually(lambda h=h: _assert_nothing_in_flight(h))


def test_rows_failing_row(service):
    _, client = service
    response = client.get("/stream/rows", params={"count": 10, "failAt": 3})
    assert response.status_code == 502, response.text
    body = response.json()
    assert body["error"] == "HANDLER_ERROR", body
    assert isinstance(body["message"], str), body
