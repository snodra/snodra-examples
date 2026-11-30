"""The HTTP side (contracts/http.md): the parameters, the request bodies and the error answers."""

import asyncio

import pytest
import snodra
from fastapi import APIRouter
from fastapi.testclient import TestClient
from starlette.datastructures import QueryParams

from example_d.http import ApiError, Params, body_value, build_http, to_api_error


def params(query: str) -> Params:
    return Params(QueryParams(query))


def test_a_text_parameter_takes_its_default_and_refuses_blank() -> None:
    assert params("").text("item", "widget") == "widget"
    assert params("item=bolt").text("item", "widget") == "bolt"
    for query, fallback in (("item=", "widget"), ("item=%20", "widget"), ("", None)):
        with pytest.raises(ApiError) as e:
            params(query).text("item", fallback)
        assert (e.value.status, e.value.code) == (400, "BAD_REQUEST")


def test_an_integer_parameter_takes_its_default_and_refuses_what_is_not_a_number_or_too_small() -> None:
    assert params("").integer("count", 10, 0) == 10
    assert params("count=0").integer("count", 10, 0) == 0
    assert params("count=7").integer("count", 10, 0) == 7
    for query in ("count=-1", "count=x", "count=", "count=1.5"):
        with pytest.raises(ApiError) as e:
            params(query).integer("count", 10, 0)
        assert e.value.code == "BAD_REQUEST", query


def test_a_value_is_a_json_string_that_is_not_blank() -> None:
    assert body_value(b'{"value": "Ada"}') == "Ada"
    for body in (b"", b"not json", b"[]", b"{}", b'{"value": 3}', b'{"value": null}', b'{"value": "  "}'):
        with pytest.raises(ApiError) as e:
            body_value(body)
        assert e.value.code == "BAD_REQUEST", body


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (snodra.HubError(snodra.ErrorCode.NO_HANDLER, "none"), 503, "NO_HANDLER"),
        (snodra.HubError(snodra.ErrorCode.TIMEOUT, "late"), 504, "TIMEOUT"),
        (snodra.HubError(snodra.ErrorCode.HANDLER_DISCONNECTED, "gone"), 503, "HANDLER_DISCONNECTED"),
        (snodra.HubError(snodra.ErrorCode.HANDLER_ERROR, "boom"), 502, "HANDLER_ERROR"),
        (snodra.HubError(snodra.ErrorCode.UNAUTHENTICATED, "who"), 502, "UNAUTHENTICATED"),
        (snodra.HubError(snodra.ErrorCode.INVALID_REQUEST, "bad"), 502, "INVALID_REQUEST"),
        (snodra.HubError(snodra.ErrorCode.PERMISSION_DENIED, "no"), 403, "PERMISSION_DENIED"),
        (snodra.HubError(snodra.ErrorCode.RESOURCE_EXHAUSTED, "full"), 503, "RESOURCE_EXHAUSTED"),
        (snodra.HubError(snodra.ErrorCode.CANCELLED, "ended"), 502, "CANCELLED"),
        # A code this library version does not know (a newer hub): no code, never a crash of the error handler.
        (snodra.HubError(99, "new"), 502, "ERROR_CODE_UNSPECIFIED"),
        (snodra.NeverSent("no hub"), 503, "UNAVAILABLE"),
        (snodra.OutcomeUnknown("lost"), 503, "UNAVAILABLE"),
        (TimeoutError(), 504, "TIMEOUT"),
        (RuntimeError("what"), 502, "ERROR_CODE_UNSPECIFIED"),
    ],
)
def test_a_failed_request_answers_the_hub_code_and_its_status(error: Exception, status: int, code: str) -> None:
    api = to_api_error(error)
    assert (api.status, api.code) == (status, code)


def test_the_error_body_and_the_unknown_routes() -> None:
    router = APIRouter()

    @router.get("/fails")
    async def fails() -> None:
        raise snodra.HubError(snodra.ErrorCode.HANDLER_ERROR, "Rows failed at row 3")

    @router.get("/refuses")
    async def refuses() -> None:
        raise ApiError.bad_request("item must not be blank")

    @router.get("/unknown-code")
    async def unknown_code() -> None:
        raise snodra.HubError(99, "a code from a newer hub")

    @router.get("/slow")
    async def slow() -> None:
        async with asyncio.timeout(0):
            await asyncio.sleep(1)

    with TestClient(build_http(lambda: {"service": "example-d"}, [router])) as client:
        assert client.get("/info").json() == {"service": "example-d"}
        response = client.get("/fails")
        assert (response.status_code, response.json()) == (
            502,
            {"error": "HANDLER_ERROR", "message": "Rows failed at row 3"},
        )
        response = client.get("/refuses")
        assert (response.status_code, response.json()["error"]) == (400, "BAD_REQUEST")
        response = client.get("/unknown-code")
        assert (response.status_code, response.json()["error"]) == (502, "ERROR_CODE_UNSPECIFIED")
        assert client.get("/slow").json()["error"] == "TIMEOUT"
        response = client.get("/nowhere")
        assert (response.status_code, response.json()["error"]) == (404, "NOT_FOUND")
