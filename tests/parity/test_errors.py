"""The error answers (contracts/http.md, "Errors"): a request the service refuses answers the contract's status and
body, `{"error", "message"}`, with the contract's `error` code. None of these requests reaches a hub or changes
anything."""

import pytest

pytestmark = pytest.mark.parity

# (what is sent, the method, the path, the query, the JSON body, the status, the `error` code)
CASES = [
    ("ring command without value", "POST", "/ring/command", None, {}, 400, "BAD_REQUEST"),
    ("ring command value not a string", "POST", "/ring/command", None, {"value": 5}, 400, "BAD_REQUEST"),
    ("ring query without value", "GET", "/ring/query", None, None, 400, "BAD_REQUEST"),
    ("rows with a negative count", "GET", "/stream/rows", {"count": "-1"}, None, 400, "BAD_REQUEST"),
    ("counter subscription without name", "GET", "/subscribe/counter", None, None, 400, "BAD_REQUEST"),
    ("failure switch neither true nor false", "POST", "/audit/failing", {"on": "maybe"}, None, 400, "BAD_REQUEST"),
    ("audit note with a blank key", "POST", "/audit/notes", None, {"key": " ", "text": "x"}, 400, "BAD_REQUEST"),
    ("audit note with a number as key", "POST", "/audit/notes", None, {"key": 5, "text": "x"}, 400, "BAD_REQUEST"),
    ("audit note with a number as text", "POST", "/audit/notes", None, {"key": "k", "text": 5}, 400, "BAD_REQUEST"),
    ("audit note with null as text", "POST", "/audit/notes", None, {"key": "k", "text": None}, 400, "BAD_REQUEST"),
    ("dead letters of an unknown processor", "GET", "/audit/dead-letters", {"processor": "nope"}, None, 400, "BAD_REQUEST"),
    ("unknown path", "GET", "/no/such/path", None, None, 404, "NOT_FOUND"),
]


@pytest.mark.parametrize(
    ("method", "path", "params", "body", "status", "code"),
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_error_answer(service, method, path, params, body, status, code):
    _, client = service
    response = client.request(method, path, params=params, json=body)
    assert response.status_code == status, response.text
    answer = response.json()
    assert answer["error"] == code, answer
    assert isinstance(answer["message"], str), answer
