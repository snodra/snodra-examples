"""The audit processor's handlers (contracts/http.md, "Audit"), called as plain functions."""

import pytest
import snodra
from fastapi.testclient import TestClient

from example_d.audit import Audit, audit_routes, reset_view
from example_d.http import build_http
from example_d.messages import AuditNote


def note(key: str, text: str) -> AuditNote:
    return AuditNote(key=key, text=text, at="2026-11-30T12:00:00.123Z")


async def test_audit_fails_on_fail_prefix() -> None:
    audit = Audit()

    with pytest.raises(RuntimeError, match="fail-1"):
        await audit.handle(note("k1", "fail-1"))
    await audit.handle(note("k2", "poison-1"))  # the switch is off: a poison note is handled
    audit.failing = True
    with pytest.raises(RuntimeError):
        await audit.handle(note("k3", "poison-2"))
    await audit.handle(note("k4", "fine"))
    audit.failing = False
    await audit.handle(note("k5", "poison-3"))

    assert [n.text for n in audit.handled] == ["poison-1", "fine", "poison-3"]


async def test_the_notifier_records_each_note_once() -> None:
    audit = Audit()
    await audit.notify(note("k1", "hello"))
    await audit.notify(note("k1", "hello"))  # the processor attempts the note again
    await audit.notify(note("k2", "hello"))
    assert [n.key for n in audit.notified] == ["k1", "k2"]


async def test_a_reset_is_recorded_with_its_target_and_ranges() -> None:
    audit = Audit()
    ranges = (snodra.ReplayRange("snodra.events", "0", "0", "9"), snodra.ReplayRange("snodra.events", "3", "4", "7"))
    await audit.reset(snodra.ResetContext("audit", "op-1", snodra.Earliest(), ranges))
    await audit.reset(snodra.ResetContext("audit", "op-2", snodra.Timestamp(1700), ranges[:1]))
    await audit.reset(snodra.ResetContext("audit", "op-3", snodra.Positions((("0", "5"), ("3", "2"))), ranges[:1]))
    await audit.reset(snodra.ResetContext("audit", "op-4", snodra.Latest(), ranges[:1]))

    assert audit.resets[0] == {
        "operationId": "op-1",
        "target": "earliest",
        "ranges": [{"partition": 0, "from": 0, "until": 9}, {"partition": 3, "from": 4, "until": 7}],
    }
    assert [r["target"] for r in audit.resets] == ["earliest", "timestamp 1700", "offsets {0=5, 3=2}", "latest"]
    assert reset_view(snodra.ResetContext("audit", "op", snodra.Latest(), ranges[:1]))["operationId"] == "op"


def test_post_audit_notes_publishes_the_note(app: snodra.App) -> None:
    http = build_http(lambda: {}, [audit_routes(app, Audit())])
    with TestClient(http) as client:
        response = client.post("/audit/notes", json={"key": "k1", "text": "hello"})
    assert response.status_code == 202, response.text
    assert (response.json()["key"], response.json()["text"]) == ("k1", "hello")
