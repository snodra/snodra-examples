"""The administration of the dead letters (contracts/http.md, "Audit": ``/audit/dead-letters/**``), through the library.

The library keeps the letters in the message store and administers them in the instance that runs their processor
(:attr:`snodra.App.dead_letters`): the same code the hub's processor controls run. These endpoints call it directly,
so they need no hub, no hub write token and no HTTP round trip; a foreign processor is refused before the library is
asked.

The answers are the contract's: a retry is always a 200 with its result (an unknown letter is ``NotFound``), a discard
of an unknown letter is a 404 ``NOT_FOUND``, and an unknown processor is a 400.
"""

from typing import Protocol

import snodra
from fastapi import APIRouter, Request, Response

from example_d.audit import AUDIT_PROCESSOR
from example_d.http import ApiError, params

PROCESSORS = ("default", AUDIT_PROCESSOR)
"""This service's event processors: the toy events' ``default`` and the audit notes' ``audit``."""


class LetterAdmin(Protocol):
    """The part of :class:`snodra.DeadLetters` this service uses."""

    async def list(self, processor: str | None = None, limit: int = 100) -> list[snodra.DeadLetter]: ...

    async def count(self, processor: str | None = None) -> int: ...

    async def retry(self, letter_id: str) -> snodra.RetryOutcome: ...

    async def retry_all(self, processor: str) -> snodra.RetryAllOutcome: ...

    async def discard(self, letter_id: str) -> bool: ...


def _optional(text: str | None) -> str | None:
    return text if text else None


def _letter_view(letter: snodra.DeadLetter) -> dict:
    """A letter as ``GET /audit/dead-letters`` shows it."""
    return {
        "id": letter.id,
        "processor": letter.processor,
        "key": letter.key,
        "eventType": letter.event_type,
        "reason": letter.reason.value,
        "attempts": letter.attempts,
        "error": f"{letter.error.type_name}: {letter.error.message}",
        "blockedBy": _optional(letter.blocked_by),
    }


def _retry_view(outcome: snodra.RetryOutcome) -> dict:
    """A retry outcome as the contract answers it, always a 200."""
    return {"result": outcome.result, "detail": _optional(outcome.detail)}


def _known(processor: str | None) -> str | None:
    """``processor`` when it is one of this service's; none is every processor."""
    if processor is None or processor in PROCESSORS:
        return processor
    raise ApiError.bad_request(f"{processor} is not a processor of this service ({', '.join(PROCESSORS)})")


def _processor_of(letter_id: str) -> str | None:
    """The processor of the letter id (``<processor>:<source>:<segment>:<position>``), when it is one of this
    service's."""
    processor, found, _ = letter_id.partition(":")
    return processor if found and processor in PROCESSORS else None


def _library_failure(error: BaseException) -> BaseException:
    """A library refusal as this service's answer: a processor this instance does not run is a 400, an instance that
    keeps no letters is ``UNAVAILABLE``, and anything else is returned as it is."""
    if isinstance(error, ValueError):  # NotRunHere names the processor
        return ApiError.bad_request(str(error))
    if isinstance(error, snodra.DeadLettersNotKept):
        return ApiError.unavailable(str(error))
    return error


class DeadLetterControl:
    """Administers the dead letters through the library's administration of one instance."""

    def __init__(self, letters: LetterAdmin) -> None:
        self._letters = letters

    async def list(self, processor: str | None, limit: int) -> list[dict]:
        """The letters of ``processor`` (every processor's when it is ``None``), oldest first, at most ``limit``."""
        processor = _known(processor)
        try:
            letters = await self._letters.list(processor, limit)
        except Exception as e:
            raise _library_failure(e) from e
        return [_letter_view(letter) for letter in letters]

    async def count(self, processor: str | None) -> int:
        """How many letters ``processor`` has (every processor of the service when it is ``None``)."""
        processor = _known(processor)
        try:
            return await self._letters.count(processor)
        except Exception as e:
            raise _library_failure(e) from e

    async def retry(self, letter_id: str) -> dict:
        """Retries the letter once. Whatever the retry did is its result, always a 200."""
        not_found = {"result": "NotFound", "detail": None}
        if _processor_of(letter_id) is None:
            return not_found
        try:
            return _retry_view(await self._letters.retry(letter_id))
        except Exception as e:
            raise _library_failure(e) from e

    async def retry_all(self, processor: str) -> dict:
        """Retries every letter of ``processor``, key by key in order."""
        processor = _known(processor)
        try:
            outcome = await self._letters.retry_all(processor)
        except Exception as e:
            raise _library_failure(e) from e
        return {
            "retried": outcome.retried,
            "failed": outcome.failed,
            "blocked": outcome.blocked,
            "skipped": outcome.skipped,
        }

    async def discard(self, letter_id: str) -> bool:
        """Discards the letter: ``False`` when there is no such letter."""
        if _processor_of(letter_id) is None:
            return False
        try:
            return await self._letters.discard(letter_id)
        except Exception as e:
            raise _library_failure(e) from e


def dead_letter_routes(control: DeadLetterControl) -> APIRouter:
    router = APIRouter()

    @router.get("/audit/dead-letters")
    async def list_letters(request: Request) -> list[dict]:
        p = params(request)
        limit = p.integer("limit", 100, 1)
        return await control.list(p.get("processor"), limit)

    @router.get("/audit/dead-letters/count")
    async def count_letters(request: Request) -> dict[str, int]:
        return {"count": await control.count(params(request).get("processor"))}

    @router.post("/audit/dead-letters/retry-all")
    async def retry_all_letters(request: Request) -> dict[str, int]:
        return await control.retry_all(params(request).get("processor") or AUDIT_PROCESSOR)

    @router.post("/audit/dead-letters/{letter_id}/retry")
    async def retry_letter(letter_id: str) -> dict:
        """Always a 200 with the result, an unknown letter included (``NotFound``)."""
        return await control.retry(letter_id)

    @router.delete("/audit/dead-letters/{letter_id}")
    async def discard_letter(letter_id: str) -> Response:
        """A 200 with no body; 404 ``NOT_FOUND`` when there is no such letter."""
        if not await control.discard(letter_id):
            raise ApiError.not_found(f"no dead letter {letter_id}")
        return Response(status_code=200)

    return router
