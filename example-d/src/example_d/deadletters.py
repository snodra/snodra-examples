"""The administration of the dead letters (contracts/http.md, "Audit": ``/audit/dead-letters/**``), through the hub.

The Python library parks the letters in the message store and works them only through the hub: it answers the hub's
dead-letter control actions (list, retry, retry-all, discard) and has no local administration API. So these endpoints
call the hub's processor-control HTTP API (``/api/v1/services/<service>/processors/<processor>/...``), which asks the
instance with the freshest status, with the hubs' write token as the credential (read from its file at every call, so
a new token needs no restart). The hubs are tried in the order given until one answers.

The answers are the contract's, whatever the hub's shape: a retry is always a 200 with its result (an unknown letter
is ``NotFound``), a discard of an unknown letter is a 404 ``NOT_FOUND``, and an unknown processor is a 400.
"""

import asyncio
import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request, Response

from example_d.audit import AUDIT_PROCESSOR
from example_d.http import ApiError, params

PROCESSORS = ("default", AUDIT_PROCESSOR)
"""This service's event processors: the toy events' ``default`` and the audit notes' ``audit``."""
HUB_LETTER_LIMIT = 100
"""The most letters the hub lists at once."""
HUB_CALL_TIMEOUT = 30.0
"""Bounds one call to one hub, in seconds."""
MAX_ANSWER = 1 << 20
"""The most of a hub's answer this service reads."""


def _read_whole(response: Any) -> bytes:
    """The whole body of an answer. One that is cut short (``http.client.IncompleteRead``) or larger than
    :data:`MAX_ANSWER` is no answer: an ``http.client.HTTPException``, so the next hub is tried."""
    length = getattr(response, "length", None)
    if length is not None and length > MAX_ANSWER:
        raise http.client.HTTPException(f"an answer of {length} bytes, more than {MAX_ANSWER}")
    return response.read()


def _known(processor: str | None) -> Sequence[str]:
    """``processor`` when it is one of this service's; none is every processor."""
    if processor is None:
        return PROCESSORS
    if processor not in PROCESSORS:
        raise ApiError.bad_request(f"{processor} is not a processor of this service ({', '.join(PROCESSORS)})")
    return (processor,)


def _processor_of(letter_id: str) -> str | None:
    """The processor of the letter id (``<processor>:<source>:<segment>:<position>``), when it is one of this
    service's."""
    processor, found, _ = letter_id.partition(":")
    return processor if found and processor in PROCESSORS else None


def _optional(text: Any) -> Any:
    return text if text else None


def _letter_view(letter: dict[str, Any]) -> dict[str, Any]:
    """A letter as ``GET /audit/dead-letters`` shows it; the hub writes an empty key, type or ``blockedBy`` for none."""
    return {
        "id": letter.get("id"),
        "processor": letter.get("processor"),
        "key": _optional(letter.get("key")),
        "eventType": _optional(letter.get("eventType")),
        "reason": letter.get("reason"),
        "attempts": letter.get("attempts", 0),
        "error": f"{letter.get('errorType', '')}: {letter.get('errorMessage', '')}",
        "blockedBy": _optional(letter.get("blockedBy")),
    }


def _hub_failure(status: int, body: bytes) -> ApiError:
    """An answer of the hub this service has no use for, as an error answer."""
    message = body.decode(errors="replace").strip()
    try:
        message = json.loads(body).get("error") or message
    except (ValueError, AttributeError):
        pass
    message = f"the hub answered {status}: {message}"
    if status in (401, 403):
        return ApiError(403, "PERMISSION_DENIED", message)
    if status == 404:
        # No live instance of this service reports the processor (yet).
        return ApiError(503, "NO_HANDLER", message)
    if status == 504:
        return ApiError(504, "TIMEOUT", message)
    return ApiError(502, "ERROR_CODE_UNSPECIFIED", message)


def _answer_of(body: bytes) -> dict[str, Any] | None:
    try:
        answer = json.loads(body)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


class HubControl:
    """Calls the hubs' dead-letter API for one service."""

    def __init__(self, urls: Sequence[str], token_file: str | None, service: str) -> None:
        self._urls = tuple(urls)
        self._token_file = token_file
        self._service = service

    def _token(self) -> str | None:
        if not self._token_file:
            return None
        try:
            with open(self._token_file, encoding="utf-8") as file:
                return file.read().strip() or None
        except OSError as e:
            raise ApiError.unavailable(f"the hubs' write token cannot be read: {e}") from None

    def _path(self, processor: str, *segments: str) -> str:
        parts = ["/api/v1/services", quote(self._service, safe=""), "processors", quote(processor, safe="")]
        parts += [quote(segment, safe=":") for segment in segments]
        return "/".join(parts)

    def _call_blocking(self, method: str, path: str) -> tuple[int, bytes]:
        token = self._token()
        failures: list[str] = []
        for base in self._urls:
            request = urllib.request.Request(base.rstrip("/") + path, method=method)
            if token:
                request.add_header("Authorization", f"Bearer {token}")
            try:
                try:
                    with urllib.request.urlopen(request, timeout=HUB_CALL_TIMEOUT) as response:
                        return response.status, _read_whole(response)
                except urllib.error.HTTPError as e:
                    with e:
                        return e.code, _read_whole(e)
            except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
                # No answer from this hub (refused, unreachable, a broken or cut answer): the next one is tried.
                failures.append(f"{base}: {getattr(e, 'reason', e)}")
        raise ApiError.unavailable("no hub answered: " + "; ".join(failures))

    async def _call(self, method: str, path: str) -> tuple[int, bytes]:
        """Sends ``method path`` to the first hub that answers: the status and the body of its answer. No hub
        answering is ``UNAVAILABLE``."""
        return await asyncio.to_thread(self._call_blocking, method, path)

    async def _page(self, processor: str, limit: int) -> dict[str, Any]:
        """The hub's first page of ``processor``'s letters, at most ``limit`` (1 to the hub's limit), and its total."""
        status, body = await self._call("GET", self._path(processor, "dead-letters") + f"?limit={limit}")
        answer = _answer_of(body)
        if status != 200 or answer is None:
            raise _hub_failure(status, body)
        return answer

    async def list(self, processor: str | None, limit: int) -> list[dict[str, Any]]:
        """The letters of ``processor`` (every processor's when it is ``None``), oldest first, at most ``limit``; the
        hub hands out at most :data:`HUB_LETTER_LIMIT` of a processor at a time."""
        letters: list[dict[str, Any]] = []
        for p in _known(processor):
            answer = await self._page(p, min(limit, HUB_LETTER_LIMIT))
            letters += answer.get("letters") or []
        letters.sort(key=lambda letter: (letter.get("parkedAtMs", 0), letter.get("id", "")))
        return [_letter_view(letter) for letter in letters[:limit]]

    async def count(self, processor: str | None) -> int:
        """How many letters ``processor`` has (every processor of the service when it is ``None``)."""
        total = 0
        for p in _known(processor):
            total += int((await self._page(p, 1)).get("total", 0))
        return total

    async def retry(self, letter_id: str) -> dict[str, Any]:
        """Retries the letter once. Whatever the retry did is its result; the hub answers some of them with 404 or
        409, the contract always with 200."""
        not_found = {"result": "NotFound", "detail": None}
        processor = _processor_of(letter_id)
        if processor is None:
            return not_found
        status, body = await self._call("POST", self._path(processor, "dead-letters", letter_id, "retry"))
        answer = _answer_of(body)
        if answer is not None and answer.get("result"):
            return {"result": answer["result"], "detail": _optional(answer.get("detail"))}
        if status == 404:
            return not_found  # no live instance reports the processor: it holds no such letter
        raise _hub_failure(status, body)

    async def retry_all(self, processor: str) -> dict[str, int]:
        """Retries every letter of ``processor``, key by key in order."""
        _known(processor)
        status, body = await self._call("POST", self._path(processor, "dead-letters", "retry-all"))
        answer = _answer_of(body)
        if status != 200 or answer is None:
            raise _hub_failure(status, body)
        return {name: int(answer.get(name, 0)) for name in ("retried", "failed", "blocked", "skipped")}

    async def discard(self, letter_id: str) -> bool:
        """Discards the letter: ``False`` when there is no such letter."""
        processor = _processor_of(letter_id)
        if processor is None:
            return False
        status, body = await self._call("DELETE", self._path(processor, "dead-letters", letter_id))
        if status == 200:
            return True
        if status == 404:
            return False
        raise _hub_failure(status, body)


def dead_letter_routes(control: HubControl) -> APIRouter:
    router = APIRouter()

    @router.get("/audit/dead-letters")
    async def list_letters(request: Request) -> list[dict[str, Any]]:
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
    async def retry_letter(letter_id: str) -> dict[str, Any]:
        """Always a 200 with the result, an unknown letter included (``NotFound``)."""
        return await control.retry(letter_id)

    @router.delete("/audit/dead-letters/{letter_id}")
    async def discard_letter(letter_id: str) -> Response:
        """A 200 with no body; 404 ``NOT_FOUND`` when there is no such letter."""
        if not await control.discard(letter_id):
            raise ApiError.not_found(f"no dead letter {letter_id}")
        return Response(status_code=200)

    return router
