"""The `audit` processor and its dead letters (contracts/http.md, "Audit"). Every running service consumes every
service's `examples.AuditNote`, so a `fail-` note parks a dead letter on every running service: each test uses a key
of its own and discards, on every running service, the letters it caused."""

from urllib.parse import quote

import httpx
import pytest

from conftest import SERVICES, eventually, unique

pytestmark = pytest.mark.parity

# A failing note is retried by the processor before it is parked: how long the tests wait for its letter.
PARKING = 60


def _publish(client, key: str, text: str) -> dict:
    response = client.post("/audit/notes", json={"key": key, "text": text})
    assert response.status_code == 202, response.text
    note = response.json()
    assert (note["key"], note["text"]) == (key, text), note
    assert isinstance(note["at"], str) and note["at"].endswith("Z"), note
    return note


def _count(client) -> int:
    response = client.get("/audit/dead-letters/count", params={"processor": "audit"})
    assert response.status_code == 200, response.text
    return response.json()["count"]


def _letters(client, key: str) -> list[dict]:
    response = client.get("/audit/dead-letters", params={"processor": "audit", "limit": 1000})
    assert response.status_code == 200, response.text
    return [letter for letter in response.json() if letter["key"] == key]


def _one_letter(client, key: str) -> dict:
    letters = _letters(client, key)
    assert len(letters) == 1, f"letters of {key}: {letters}"
    return letters[0]


def _path(letter: dict) -> str:
    return f"/audit/dead-letters/{quote(letter['id'], safe=':')}"


def _assert_own(client, key: str, expected: int) -> None:
    """`key`'s letters number `expected`, and the count covers them. Other letters may come and go meanwhile (a note
    of the built-in schedule parked late), so the count is checked as a lower bound only."""
    letters = _letters(client, key)
    assert len(letters) == expected, f"letters of {key}: {letters}"
    count = _count(client)
    assert count >= expected, f"{count} dead letters, at least {expected} expected"


def _discard_everywhere(key: str, own: str, own_done: bool) -> list[str]:
    """Discards the letters of `key` on every running service. On the others it waits for the letter to be parked
    first (a note reaches the services at different moments); on `own`, the service under test, it discards what is
    there, unless the test already did (`own_done`). Returns what went wrong."""
    problems = []
    for name, url in SERVICES.items():
        if name == own and own_done:
            continue
        with httpx.Client(base_url=url, timeout=30.0) as client:
            try:
                if name == own:
                    letters = _letters(client, key)
                else:
                    letters = [eventually(lambda: _one_letter(client, key), timeout=PARKING)]
                for letter in letters:
                    response = client.delete(_path(letter))
                    assert response.status_code in (200, 404), response.text
            except (AssertionError, httpx.HTTPError) as e:
                problems.append(f"{name}: {e}")
    return problems


def test_audit_note_is_handled(service):
    _, client = service
    key = unique("note")
    text = f"hello-{key}"
    _publish(client, key, text)

    def handled() -> None:
        response = client.get("/audit/handled")
        assert response.status_code == 200, response.text
        assert any(n["key"] == key and n["text"] == text for n in response.json()), f"{key} not handled yet"

    eventually(handled)


def test_audit_dead_letter_retry_and_discard(service):
    name, client = service
    key = unique("letter")
    published = passed = False
    try:
        _publish(client, key, f"fail-{key}")
        published = True

        eventually(lambda: _assert_own(client, key, 1), timeout=PARKING)
        letter = _one_letter(client, key)
        assert letter["processor"] == "audit", letter
        assert letter["eventType"] == "examples.AuditNote", letter
        assert letter["reason"] == "HANDLER_FAILED", letter
        assert letter["attempts"] >= 1, letter
        assert letter["blockedBy"] is None, letter
        assert isinstance(letter["error"], str), letter

        # A `fail-` note always fails: the retry runs the handler, which fails again, and the letter stays.
        response = client.post(f"{_path(letter)}/retry")
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["result"] == "Failed", result
        assert isinstance(result["detail"], str) and result["detail"], result
        _assert_own(client, key, 1)
        assert _one_letter(client, key)["attempts"] == letter["attempts"] + 1

        response = client.delete(_path(letter))
        assert response.status_code == 200, response.text
        eventually(lambda: _assert_own(client, key, 0))

        response = client.delete(_path(letter))
        assert response.status_code == 404, response.text
        assert response.json()["error"] == "NOT_FOUND"
        passed = True
    finally:
        if published:
            # Every other running service parked the note too. After a failure the cleanup is best effort.
            problems = _discard_everywhere(key, own=name, own_done=passed)
            if passed:
                assert not problems, problems
