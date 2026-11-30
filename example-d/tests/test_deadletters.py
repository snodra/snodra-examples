"""The dead letters through the hubs' HTTP API (example_d.deadletters), against a fake hub."""

import json
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from example_d.deadletters import HubControl
from example_d.http import ApiError

BASE = "/api/v1/services/example-d/processors"
LETTER = {
    "id": "audit:snodra.events:0:42",
    "processor": "audit",
    "source": "snodra.events",
    "segment": 0,
    "position": 42,
    "key": "k1",
    "eventId": "e-1",
    "eventType": "examples.AuditNote",
    "reason": "HANDLER_FAILED",
    "errorType": "RuntimeError",
    "errorMessage": "the note fail-1 fails on purpose",
    "blockedBy": "",
    "attempts": 3,
    "parkedAtMs": 2,
    "lastAttemptAtMs": 3,
}
SEQUENCED = LETTER | {
    "id": "audit:snodra.events:0:43",
    "position": 43,
    "reason": "SEQUENCED",
    "errorType": "Sequenced",
    "attempts": 0,
    "blockedBy": "audit:snodra.events:0:42",
    "parkedAtMs": 4,
}
DEFAULT_LETTER = LETTER | {"id": "default:snodra.events:1:7", "processor": "default", "key": "", "parkedAtMs": 1}


class FakeHub:
    """Answers the dead-letter routes from `answers` ({(method, path): (status, body)}) and records each request."""

    def __init__(self) -> None:
        self.answers: dict[tuple[str, str], tuple[int, dict]] = {}
        self.requests: list[tuple[str, str, str | None]] = []
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                hub.requests.append((self.command, self.path, self.headers.get("Authorization")))
                status, body = hub.answers.get((self.command, self.path), (404, {"error": "unknown processor"}))
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_DELETE = _answer

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class BrokenHub:
    """Reads one request per connection and answers ``answer`` raw, then closes: no valid HTTP answer."""

    def __init__(self, answer: bytes) -> None:
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.listener.getsockname()[1]}"
        self.answer = answer
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            with connection:
                connection.recv(65536)
                connection.sendall(self.answer)

    def close(self) -> None:
        self.listener.close()


@pytest.fixture
def hub() -> Iterator[FakeHub]:
    fake = FakeHub()
    yield fake
    fake.close()


@pytest.fixture
def token(tmp_path: Path) -> Path:
    path = tmp_path / "dashboard-write.token"
    path.write_text("secret-token\n")
    return path


def control(hub: FakeHub, token: Path, *, first: str | None = None) -> HubControl:
    urls = (first, hub.url) if first else (hub.url,)
    return HubControl(urls, str(token), "example-d")


async def test_letters_are_listed_oldest_first_with_the_contract_fields(hub: FakeHub, token: Path) -> None:
    hub.answers[("GET", f"{BASE}/audit/dead-letters?limit=100")] = (200, {"total": 2, "letters": [LETTER, SEQUENCED]})
    hub.answers[("GET", f"{BASE}/default/dead-letters?limit=100")] = (200, {"total": 1, "letters": [DEFAULT_LETTER]})

    letters = await control(hub, token).list(None, 100)

    assert [letter["id"] for letter in letters] == [DEFAULT_LETTER["id"], LETTER["id"], SEQUENCED["id"]]
    assert letters[0]["key"] is None
    assert letters[1] == {
        "id": "audit:snodra.events:0:42",
        "processor": "audit",
        "key": "k1",
        "eventType": "examples.AuditNote",
        "reason": "HANDLER_FAILED",
        "attempts": 3,
        "error": "RuntimeError: the note fail-1 fails on purpose",
        "blockedBy": None,
    }
    assert letters[2]["blockedBy"] == LETTER["id"]
    assert all(auth == "Bearer secret-token" for _, _, auth in hub.requests)


async def test_a_list_is_cut_at_the_limit_and_the_hubs_limit(hub: FakeHub, token: Path) -> None:
    hub.answers[("GET", f"{BASE}/audit/dead-letters?limit=1")] = (200, {"total": 2, "letters": [LETTER]})
    hub.answers[("GET", f"{BASE}/audit/dead-letters?limit=100")] = (200, {"total": 2, "letters": [LETTER, SEQUENCED]})

    assert [x["id"] for x in await control(hub, token).list("audit", 1)] == [LETTER["id"]]
    assert len(await control(hub, token).list("audit", 1000)) == 2


async def test_the_count_is_the_hubs_total(hub: FakeHub, token: Path) -> None:
    hub.answers[("GET", f"{BASE}/audit/dead-letters?limit=1")] = (200, {"total": 2, "letters": [LETTER]})
    hub.answers[("GET", f"{BASE}/default/dead-letters?limit=1")] = (200, {"total": 1, "letters": [DEFAULT_LETTER]})

    assert await control(hub, token).count("audit") == 2
    assert await control(hub, token).count(None) == 3


async def test_an_unknown_processor_is_a_bad_request(hub: FakeHub, token: Path) -> None:
    for call in (
        control(hub, token).list("orders", 10),
        control(hub, token).count("orders"),
        control(hub, token).retry_all("orders"),
    ):
        with pytest.raises(ApiError) as e:
            await call
        assert (e.value.status, e.value.code) == (400, "BAD_REQUEST")
    assert hub.requests == []


async def test_a_retry_always_answers_its_result(hub: FakeHub, token: Path) -> None:
    letter = LETTER["id"]
    path = f"{BASE}/audit/dead-letters/{letter}/retry"
    hub.answers[("POST", path)] = (200, {"result": "Failed", "detail": "RuntimeError: again"})
    assert await control(hub, token).retry(letter) == {"result": "Failed", "detail": "RuntimeError: again"}

    hub.answers[("POST", path)] = (409, {"result": "Blocked", "detail": "audit:snodra.events:0:41"})
    assert await control(hub, token).retry(letter) == {"result": "Blocked", "detail": "audit:snodra.events:0:41"}

    hub.answers[("POST", path)] = (200, {"result": "Retried", "detail": ""})
    assert await control(hub, token).retry(letter) == {"result": "Retried", "detail": None}

    hub.answers[("POST", path)] = (404, {"result": "NotFound", "detail": ""})
    assert await control(hub, token).retry(letter) == {"result": "NotFound", "detail": None}

    # A letter of no processor of this service: nothing to ask.
    assert await control(hub, token).retry("orders:snodra.events:0:1") == {"result": "NotFound", "detail": None}


async def test_retry_all_answers_the_counts(hub: FakeHub, token: Path) -> None:
    hub.answers[("POST", f"{BASE}/audit/dead-letters/retry-all")] = (
        200,
        {"service": "example-d", "retried": 1, "failed": 2, "blocked": 3, "skipped": 4},
    )
    assert await control(hub, token).retry_all("audit") == {"retried": 1, "failed": 2, "blocked": 3, "skipped": 4}


async def test_a_discard_says_whether_the_letter_was_there(hub: FakeHub, token: Path) -> None:
    letter = LETTER["id"]
    hub.answers[("DELETE", f"{BASE}/audit/dead-letters/{letter}")] = (200, {"discarded": True})
    assert await control(hub, token).discard(letter) is True
    hub.answers[("DELETE", f"{BASE}/audit/dead-letters/{letter}")] = (404, {"error": "no such letter"})
    assert await control(hub, token).discard(letter) is False


async def test_a_refused_write_is_permission_denied(hub: FakeHub, token: Path) -> None:
    hub.answers[("POST", f"{BASE}/audit/dead-letters/retry-all")] = (403, {"error": "controls are disabled"})
    with pytest.raises(ApiError) as e:
        await control(hub, token).retry_all("audit")
    assert (e.value.status, e.value.code) == (403, "PERMISSION_DENIED")


async def test_the_next_hub_is_tried_when_one_does_not_answer(hub: FakeHub, token: Path) -> None:
    hub.answers[("GET", f"{BASE}/audit/dead-letters?limit=1")] = (200, {"total": 5, "letters": []})
    assert await control(hub, token, first="http://127.0.0.1:1").count("audit") == 5


async def test_no_hub_answering_is_unavailable(token: Path) -> None:
    with pytest.raises(ApiError) as e:
        await HubControl(("http://127.0.0.1:1",), str(token), "example-d").count("audit")
    assert (e.value.status, e.value.code) == (503, "UNAVAILABLE")


@pytest.mark.parametrize(
    "broken",
    [
        b"garbage\r\n\r\n",  # http.client.BadStatusLine
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n{",  # IncompleteRead
    ],
    ids=["bad-status-line", "incomplete-read"],
)
async def test_a_broken_answer_is_no_answer_and_the_next_hub_is_tried(hub: FakeHub, token: Path, broken: bytes) -> None:
    first = BrokenHub(broken)
    try:
        hub.answers[("GET", f"{BASE}/audit/dead-letters?limit=1")] = (200, {"total": 4, "letters": []})
        assert await control(hub, token, first=first.url).count("audit") == 4

        with pytest.raises(ApiError) as e:
            await HubControl((first.url,), str(token), "example-d").count("audit")
        assert (e.value.status, e.value.code) == (503, "UNAVAILABLE")
    finally:
        first.close()
