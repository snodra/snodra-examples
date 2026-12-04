"""The HTTP side (contracts/http.md): what every route shares, the FastAPI app, GET /info, the parameters and the error
answers.

Every error answer is ``{"error", "message"}``: ``BAD_REQUEST`` (400) and ``NOT_FOUND`` (404) are the service's own;
a request through the hub that fails answers the hub's error code name with its status, ``UNAVAILABLE`` (503) when no
hub took it (:func:`to_api_error`). The routes read their parameters and bodies themselves (:class:`Params`,
:func:`body_value`), so a refused one is always the contract's 400 and never FastAPI's own 422.
"""

import json
import logging
from collections.abc import Callable, Iterable
from typing import Any

import snodra
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import QueryParams
from starlette.exceptions import HTTPException

from example_d.partner import PARTNER_SOURCE, notification_of
from example_d.settings import Settings

log = logging.getLogger("example_d.http")


class ApiError(Exception):
    """An error answer: its status, its error code and its message (for people)."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.status = status
        self.code = code
        self.message = message

    @classmethod
    def bad_request(cls, message: str) -> "ApiError":
        return cls(400, "BAD_REQUEST", message)

    @classmethod
    def not_found(cls, message: str) -> "ApiError":
        return cls(404, "NOT_FOUND", message)

    @classmethod
    def unavailable(cls, message: str) -> "ApiError":
        return cls(503, "UNAVAILABLE", message)


STATUS = {
    snodra.ErrorCode.NO_HANDLER: 503,
    snodra.ErrorCode.TIMEOUT: 504,
    snodra.ErrorCode.HANDLER_DISCONNECTED: 503,
    snodra.ErrorCode.HANDLER_ERROR: 502,
    snodra.ErrorCode.UNAUTHENTICATED: 502,
    snodra.ErrorCode.INVALID_REQUEST: 502,
    snodra.ErrorCode.PERMISSION_DENIED: 403,
    snodra.ErrorCode.RESOURCE_EXHAUSTED: 503,
    snodra.ErrorCode.CANCELLED: 502,
}
"""The status of each hub error code (contracts/http.md, "Errors")."""


def code_name(code: int) -> str:
    """The name of a hub error code; ``ERROR_CODE_UNSPECIFIED`` for one this library version does not know."""
    try:
        return snodra.ErrorCode(code).name
    except ValueError:
        return "ERROR_CODE_UNSPECIFIED"


def to_api_error(error: BaseException) -> ApiError:
    """How ``error`` is answered. The service's own errors keep theirs. A failed request through the hub answers the
    code of the hub's or the handler's :class:`snodra.HubError`; :class:`snodra.NeverSent` (written to no hub) and
    :class:`snodra.OutcomeUnknown` (its hub stream was lost) are the service's own ``UNAVAILABLE``; a deadline of the
    service's own that passed is ``TIMEOUT``; anything else has no code."""
    if isinstance(error, ApiError):
        return error
    message = str(error) or type(error).__name__
    if isinstance(error, snodra.HubError):
        name = code_name(error.code)
        return ApiError(STATUS.get(error.code, 502), name, error.message)
    if isinstance(error, snodra.NeverSent | snodra.OutcomeUnknown):
        return ApiError.unavailable(message)
    if isinstance(error, TimeoutError):
        return ApiError(504, "TIMEOUT", message)
    return ApiError(502, "ERROR_CODE_UNSPECIFIED", message)


def answer(error: ApiError) -> JSONResponse:
    if error.status >= 500:
        log.warning("request failed: %s %s", error.code, error.message)
    return JSONResponse({"error": error.code, "message": error.message}, status_code=error.status)


class Params:
    """A request's query parameters."""

    def __init__(self, query: QueryParams) -> None:
        self._query = query

    def get(self, name: str) -> str | None:
        """The value of ``name``, ``None`` when it is absent or empty."""
        return self._query.get(name) or None

    def text(self, name: str, fallback: str | None) -> str:
        """``name`` as a string that is not blank; ``fallback`` when it is absent (``None``: it is required)."""
        value = self._query.get(name)
        if value is None:
            if fallback is None:
                raise ApiError.bad_request(f"{name} is required")
            return fallback
        if not value.strip():
            raise ApiError.bad_request(f"{name} must not be blank")
        return value

    def integer(self, name: str, fallback: int, minimum: int) -> int:
        """``name`` as an integer of at least ``minimum``; ``fallback`` when it is absent."""
        value = self._query.get(name)
        if value is None:
            return fallback
        try:
            number = int(value.strip(), 10)
        except ValueError:
            raise ApiError.bad_request(f"{name} must be a number") from None
        if number < minimum:
            raise ApiError.bad_request(f"{name} must be at least {minimum}")
        return number


def params(request: Request) -> Params:
    return Params(request.query_params)


def json_object(body: bytes, what: str) -> dict[str, Any]:
    """The request body as a JSON object; anything else is a 400."""
    try:
        value = json.loads(body)
    except ValueError as e:
        raise ApiError.bad_request(f"the body is not {what}: {e}") from None
    if not isinstance(value, dict):
        raise ApiError.bad_request(f"the body is not {what}: a JSON object is wanted")
    return value


# 2**31: the first integer beyond a 32-bit signed one, the bound of every integer body field.
_BEYOND_INT32 = 2**31


class BodyFields:
    """The fields of a request body that is a JSON object. Each field has the JSON type its endpoint names: a string
    given as a number, boolean, object, array or ``null`` is a 400. An integer is any JSON number with an integral
    value (``3``, ``3.0``, ``3e0``, as JSON Schema's ``integer``) within a 32-bit signed integer; a number with a
    fractional part, one above 2147483647 (or below its negative bound), a string, a boolean and ``null`` are a 400.
    Nothing is converted from one JSON type into another (contracts/http.md)."""

    def __init__(self, body: bytes, what: str) -> None:
        self._fields = json_object(body, what)

    def has(self, name: str) -> bool:
        """Whether the body names ``name`` (with any value, ``null`` included)."""
        return name in self._fields

    def text(self, name: str) -> str:
        """``name``, a JSON string that is not blank."""
        value = self._fields.get(name)
        if not isinstance(value, str):
            raise ApiError.bad_request(f"{name} must be a JSON string")
        if not value.strip():
            raise ApiError.bad_request(f"{name} must not be blank")
        return value

    def integer(self, name: str, minimum: int) -> int:
        """``name``, a JSON number with an integral value (``3.0`` is 3) of at least ``minimum``, and within a 32-bit
        signed integer (``true`` is no integer, although Python's ``bool`` is an ``int``)."""
        value = self._fields.get(name)
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ApiError.bad_request(f"{name} must be a JSON integer")
        if not -_BEYOND_INT32 <= value < _BEYOND_INT32:
            raise ApiError.bad_request(f"{name} is too large")
        if value < minimum:
            raise ApiError.bad_request(f"{name} must be at least {minimum}")
        return value


def path_id(value: str, name: str) -> str:
    """An id of the path, a 400 when it is blank."""
    if not value.strip():
        raise ApiError.bad_request(f"{name} must not be blank")
    return value


_CODEC = snodra.JsonCodec()


def wire(message: object) -> Any:
    """``message`` as the library writes it on the wire (camelCase field names), for an answer that shows it so."""
    return json.loads(_CODEC.encode(message))


def body_value(body: bytes) -> str:
    """The value of a request body ``{"value": "..."}``: a JSON string that is not blank."""
    value = json_object(body, "a JSON object").get("value")
    if not isinstance(value, str):
        raise ApiError.bad_request("value must be a JSON string")
    if not value.strip():
        raise ApiError.bad_request("value must not be blank")
    return value


MAX_PARTNER_WEBHOOK_BODY = 1 << 20
"""The most of a partner webhook body this service accepts; a larger request is refused before verification."""


def partner_routes(app: snodra.App, settings: Settings) -> APIRouter:
    """``POST /partner/webhook`` (contracts/http.md, "Partner sagas"): the partner's webhook. The whole raw body is
    verified against the shared secret before it is read as a notification, then the notification goes to the library's
    ingress, which applies a delivery once by its ``deliveryId`` (the source ``partner``, shared with the topic). No
    body in the answers: 200 for a new and a repeated delivery, 401 for a missing or wrong secret or signature, 400 for
    a body that is no notification, 413 for a body over ``MAX_PARTNER_WEBHOOK_BODY``, 500 for any other failure (the
    partner retries)."""
    router = APIRouter()

    @router.post("/partner/webhook")
    async def partner_webhook(request: Request) -> Response:
        body = await request.body()
        if len(body) > MAX_PARTNER_WEBHOOK_BODY:
            return Response(status_code=413)
        if not snodra.verify_webhook(settings.partner_webhook_secret, None, request.headers, body):
            return Response(status_code=401)
        try:
            notification = notification_of(body)
        except ValueError:
            return Response(status_code=400)
        try:
            await app.accept_external(PARTNER_SOURCE, notification.delivery_id, notification.answered())
        except Exception as error:
            log.warning(
                "the partner's webhook delivery %s failed; the partner will retry: %r", notification.delivery_id, error
            )
            return Response(status_code=500)
        return Response(status_code=200)

    return router


def build_http(info: Callable[[], dict[str, Any]], routers: Iterable[APIRouter]) -> FastAPI:
    """The HTTP app: ``GET /info`` answers ``info()``, then every router; an error raised by a route is answered as an
    error body, and anything else (an unknown path) as ``NOT_FOUND``."""
    http = FastAPI(title="example-d", openapi_url=None, docs_url=None, redoc_url=None)

    @http.get("/info")
    async def get_info() -> JSONResponse:
        return JSONResponse(info())

    for router in routers:
        http.include_router(router)

    @http.exception_handler(ApiError)
    async def api_error(_: Request, error: ApiError) -> JSONResponse:
        return answer(error)

    @http.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> JSONResponse:
        code = "NOT_FOUND" if error.status_code == 404 else "BAD_REQUEST"
        return JSONResponse({"error": code, "message": str(error.detail)}, status_code=error.status_code)

    # A failed request through the hub, and a deadline of the service's own. Anything else is a bug: Starlette answers
    # it with this handler too and logs it.
    for failure in (snodra.SnodraError, TimeoutError, Exception):

        @http.exception_handler(failure)
        async def request_failed(_: Request, error: Exception) -> JSONResponse:
            return answer(to_api_error(error))

    return http
