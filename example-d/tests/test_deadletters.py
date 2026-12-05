"""The dead letters through the library's administration (example_d.deadletters), with a fake library."""

import pytest
import snodra
from fastapi.testclient import TestClient

from example_d.deadletters import DeadLetterControl, dead_letter_routes
from example_d.http import ApiError, build_http


def letter(
    letter_id: str,
    processor: str = "audit",
    *,
    key: str | None = "k1",
    event_type: str | None = "examples.AuditNote",
    reason: snodra.DeadLetterReason = snodra.DeadLetterReason.HANDLER_FAILED,
    error: snodra.DeadLetterError | None = None,
    blocked_by: str | None = None,
    attempts: int = 3,
    parked_at_ms: int = 2,
) -> snodra.DeadLetter:
    return snodra.DeadLetter(
        id=letter_id,
        processor=processor,
        source="snodra.events",
        segment="0",
        position="42",
        key=key,
        event_id="e-1",
        event_type=event_type,
        headers={},
        payload=b"",
        reason=reason,
        error=error or snodra.DeadLetterError.new("RuntimeError", "the note fail-1 fails on purpose"),
        blocked_by=blocked_by,
        attempts=attempts,
        parked_at_ms=parked_at_ms,
        last_attempt_at_ms=parked_at_ms,
        expire_at_ms=0,
        replay=False,
    )


class FakeLetters:
    """The methods of :class:`snodra.DeadLetters` the control calls, with fixed answers and call records."""

    def __init__(self) -> None:
        self.all = [
            letter("audit:snodra.events:0:42", parked_at_ms=2),
            letter(
                "audit:snodra.events:0:43",
                reason=snodra.DeadLetterReason.SEQUENCED,
                error=snodra.DeadLetterError.sequenced("audit:snodra.events:0:42"),
                blocked_by="audit:snodra.events:0:42",
                attempts=0,
                parked_at_ms=3,
            ),
            letter(
                "default:snodra.events:1:7",
                "default",
                key=None,
                event_type=None,
                reason=snodra.DeadLetterReason.INVALID,
                error=snodra.DeadLetterError.invalid("no type header"),
                attempts=0,
                parked_at_ms=1,
            ),
        ]
        self.retries = {
            "audit:snodra.events:0:42": snodra.RetryOutcome("Failed", "RuntimeError: again"),
            "audit:snodra.events:0:43": snodra.RetryOutcome("Blocked", "audit:snodra.events:0:42"),
            "audit:snodra.events:0:44": snodra.RetryOutcome("Retried"),
            "audit:snodra.events:0:45": snodra.RetryOutcome(
                "Skipped", "letter is version 2, the processor consumes version 1"
            ),
            "default:snodra.events:1:7": snodra.RetryOutcome("NotRetriable"),
        }
        self.retried = snodra.RetryAllOutcome(retried=1, failed=2, blocked=3, skipped=4)
        self.discarded = {"audit:snodra.events:0:42": True}
        self.calls: list[str] = []
        self.list_error: BaseException | None = None

    def _filtered(self, processor: str | None) -> list[snodra.DeadLetter]:
        letters = [item for item in self.all if processor is None or item.processor == processor]
        return sorted(letters, key=lambda item: (item.parked_at_ms, item.id))

    async def list(self, processor: str | None = None, limit: int = 100) -> list[snodra.DeadLetter]:
        self.calls.append(f"list {processor!r} {limit}")
        if self.list_error is not None:
            raise self.list_error
        return self._filtered(processor)[:limit]

    async def count(self, processor: str | None = None) -> int:
        self.calls.append(f"count {processor!r}")
        return len(self._filtered(processor))

    async def retry(self, letter_id: str) -> snodra.RetryOutcome:
        self.calls.append(f"retry {letter_id}")
        return self.retries.get(letter_id, snodra.RetryOutcome("NotFound"))

    async def retry_all(self, processor: str) -> snodra.RetryAllOutcome:
        self.calls.append(f"retry_all {processor}")
        return self.retried

    async def discard(self, letter_id: str) -> bool:
        self.calls.append(f"discard {letter_id}")
        return self.discarded.get(letter_id, False)


def control(letters: FakeLetters | None = None) -> DeadLetterControl:
    return DeadLetterControl(letters or FakeLetters())


async def test_letters_are_listed_oldest_first_with_the_contract_fields() -> None:
    letters = await control().list(None, 100)

    assert [item["id"] for item in letters] == [
        "default:snodra.events:1:7",
        "audit:snodra.events:0:42",
        "audit:snodra.events:0:43",
    ]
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
    assert letters[2]["blockedBy"] == letters[1]["id"]


async def test_a_list_larger_than_a_hundred_is_not_cut() -> None:
    fake = FakeLetters()
    fake.all = [letter(f"audit:snodra.events:0:{1000 + i}", parked_at_ms=4000 + i) for i in range(150)]
    assert len(await control(fake).list("audit", 1000)) == 150


async def test_the_count_is_the_library_count() -> None:
    assert await control().count("audit") == 2
    assert await control().count(None) == 3


async def test_an_unknown_processor_is_a_bad_request() -> None:
    fake = FakeLetters()
    for call in (control(fake).list("orders", 10), control(fake).count("orders"), control(fake).retry_all("orders")):
        with pytest.raises(ApiError) as e:
            await call
        assert (e.value.status, e.value.code) == (400, "BAD_REQUEST")
    assert fake.calls == []


async def test_a_retry_always_answers_its_result() -> None:
    fake = FakeLetters()
    c = control(fake)
    cases = {
        "audit:snodra.events:0:42": {"result": "Failed", "detail": "RuntimeError: again"},
        "audit:snodra.events:0:43": {"result": "Blocked", "detail": "audit:snodra.events:0:42"},
        "audit:snodra.events:0:44": {"result": "Retried", "detail": None},
        "audit:snodra.events:0:45": {
            "result": "Skipped",
            "detail": "letter is version 2, the processor consumes version 1",
        },
        "default:snodra.events:1:7": {"result": "NotRetriable", "detail": None},
        "audit:snodra.events:0:99": {"result": "NotFound", "detail": None},
        "orders:snodra.events:0:1": {"result": "NotFound", "detail": None},
        "nonsense": {"result": "NotFound", "detail": None},
    }
    for letter_id, want in cases.items():
        assert await c.retry(letter_id) == want
    assert "retry orders:snodra.events:0:1" not in fake.calls
    assert "retry nonsense" not in fake.calls


async def test_retry_all_answers_the_counts() -> None:
    assert await control().retry_all("audit") == {"retried": 1, "failed": 2, "blocked": 3, "skipped": 4}


async def test_a_discard_says_whether_the_letter_was_there() -> None:
    c = control()
    assert await c.discard("audit:snodra.events:0:42") is True
    assert await c.discard("audit:snodra.events:0:99") is False
    assert await c.discard("orders:snodra.events:0:1") is False


def test_the_http_limit_reaches_the_library() -> None:
    fake = FakeLetters()
    http = build_http(lambda: {}, [dead_letter_routes(control(fake))])
    with TestClient(http) as client:
        response = client.get("/audit/dead-letters", params={"processor": "audit", "limit": 250})
    assert response.status_code == 200, response.text
    assert fake.calls[-1] == "list 'audit' 250"


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (snodra.NotRunHere("processor orders does not run here"), 400, "BAD_REQUEST"),
        (snodra.DeadLettersNotKept("no message store"), 503, "UNAVAILABLE"),
    ],
)
def test_a_library_refusal_is_mapped_through_the_route(error: BaseException, status: int, code: str) -> None:
    fake = FakeLetters()
    fake.list_error = error
    http = build_http(lambda: {}, [dead_letter_routes(control(fake))])
    with TestClient(http) as client:
        response = client.get("/audit/dead-letters", params={"processor": "audit"})
    assert response.status_code == status, response.text
    assert response.json()["error"] == code
