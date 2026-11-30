"""The partner as carrier (contracts/partner.md): the job example-d submits, and how the partner's answers and errors
are classified for the saga relay."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator

import httpx2
import pytest
import snodra

from example_d.partner import Partner, PartnerJob, PartnerRefused


def partner_answering(handler) -> Partner:
    return Partner("http://partner.test/", transport=httpx2.MockTransport(handler))


async def test_submit_sends_the_idempotency_key_and_no_reply_target() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={"jobId": "ship-1", "status": "ACCEPTED", "duplicate": False})

    await partner_answering(handler).submit("ship-1", "webhook-ada", "saga-1:3")

    assert len(seen) == 1
    request = seen[0]
    assert (request.method, str(request.url)) == ("POST", "http://partner.test/jobs")
    assert request.headers["Idempotency-Key"] == "saga-1:3"
    assert request.headers["content-type"] == "application/json"
    assert json.loads(request.content) == {"jobId": "ship-1", "name": "webhook-ada"}


@pytest.mark.parametrize("status", [503, 500, 429])
async def test_a_503_and_a_429_are_retryable(status: int) -> None:
    partner = partner_answering(lambda _: httpx2.Response(status, text="busy"))
    with pytest.raises(snodra.Retryable):
        await partner.submit("ship-1", "ada", "k-1")


async def test_a_400_is_permanent() -> None:
    partner = partner_answering(lambda _: httpx2.Response(400, text="no job"))
    with pytest.raises(PartnerRefused) as e:
        await partner.submit("ship-1", "ada", "k-1")
    assert not snodra.is_retryable(e.value)
    assert not snodra.is_unknown_outcome(e.value)


@pytest.fixture
async def breaking_server() -> AsyncIterator[str]:
    """A server that reads a whole request and closes the connection without an answer, as a crash- job does."""

    async def read_and_close(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        length = next(
            (int(line.split(b":", 1)[1]) for line in head.split(b"\r\n") if line.lower().startswith(b"content-length")),
            0,
        )
        await reader.readexactly(length)
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(read_and_close, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.close()
        await server.wait_closed()


async def test_a_connection_broken_after_the_request_is_an_unknown_outcome(breaking_server: str) -> None:
    with pytest.raises(snodra.UnknownOutcome):
        await Partner(breaking_server).submit("ship-1", "crash-ada", "k-1")


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_an_unreachable_partner_is_retryable() -> None:
    with pytest.raises(snodra.Retryable):
        await Partner(f"http://127.0.0.1:{_closed_port()}").submit("ship-1", "ada", "k-1")

    def times_out(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectTimeout("no answer to the connect", request=request)

    with pytest.raises(snodra.Retryable):
        await partner_answering(times_out).submit("ship-1", "ada", "k-1")
    with pytest.raises(snodra.Retryable):
        await Partner(f"http://127.0.0.1:{_closed_port()}").status("ship-1")


async def test_status_done_and_not_found() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        job = request.url.path.removeprefix("/jobs/")
        if job == "ship-done":
            return httpx2.Response(200, json={"jobId": job, "name": "webhook-ada", "status": "DONE"})
        if job == "ship-pending":
            return httpx2.Response(200, json={"jobId": job, "name": "poll-ada", "status": "PENDING"})
        if job == "ship-broken":
            return httpx2.Response(502, text="bad gateway")
        return httpx2.Response(404, text="no such job")

    partner = partner_answering(handler)
    done = await partner.status("ship-done")
    assert done == PartnerJob(job_id="ship-done", name="webhook-ada", status="DONE")
    assert done.done
    pending = await partner.status("ship-pending")
    assert pending is not None and not pending.done
    assert await partner.status("ship-unknown") is None
    with pytest.raises(snodra.Retryable):
        await partner.status("ship-broken")
