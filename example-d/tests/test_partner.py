"""The partner as carrier (contracts/partner.md): the job example-d submits, how the partner's answers and errors are
classified for the saga relay, and the webhook and topic its notifications arrive on."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx2
import pytest
import snodra

from example_d.http import MAX_PARTNER_WEBHOOK_BODY, build_http, partner_routes
from example_d.partner import Partner, PartnerJob, PartnerRefused, notification_of, translate_partner
from example_d.settings import Settings
from example_d.story_messages import LabelReady

WEBHOOK_SECRET = "test-partner-webhook-secret"
REPLY_WEBHOOK = "http://example-d:8080/partner/webhook"
REPLY_TOPIC = "partner.example-d.events"
NOTIFICATION = b'{"deliveryId":"printed-ship-1-k:0","jobId":"ship-1","name":"webhook-ada"}'


def partner_answering(handler) -> Partner:
    return Partner("http://partner.test/", REPLY_WEBHOOK, REPLY_TOPIC, transport=httpx2.MockTransport(handler))


async def test_submit_sends_the_idempotency_key_and_the_reply_targets() -> None:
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
    assert json.loads(request.content) == {
        "jobId": "ship-1",
        "name": "webhook-ada",
        "replyWebhook": REPLY_WEBHOOK,
        "replyTopic": REPLY_TOPIC,
    }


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
        await Partner(breaking_server, REPLY_WEBHOOK, REPLY_TOPIC).submit("ship-1", "crash-ada", "k-1")


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_an_unreachable_partner_is_retryable() -> None:
    with pytest.raises(snodra.Retryable):
        await Partner(f"http://127.0.0.1:{_closed_port()}", REPLY_WEBHOOK, REPLY_TOPIC).submit("ship-1", "ada", "k-1")

    def times_out(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectTimeout("no answer to the connect", request=request)

    with pytest.raises(snodra.Retryable):
        await partner_answering(times_out).submit("ship-1", "ada", "k-1")
    with pytest.raises(snodra.Retryable):
        await Partner(f"http://127.0.0.1:{_closed_port()}", REPLY_WEBHOOK, REPLY_TOPIC).status("ship-1")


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


@dataclass
class Webhook:
    app: snodra.App
    seen: list[LabelReady]
    client: httpx2.AsyncClient


@pytest.fixture
async def webhook() -> AsyncIterator[Webhook]:
    """A started app with the webhook route and a handler counting the LabelReady events it applies."""
    app = snodra.App(
        snodra.Settings(service_name="example-d", hub_address=("127.0.0.1:1",)),
        store=snodra.MemoryStore(),
        event_store=snodra.MemoryEventStore(),
    )
    seen: list[LabelReady] = []

    @app.event_handler
    async def on_label(event: LabelReady) -> None:
        seen.append(event)

    await app.start()
    settings = Settings.from_env({"PARTNER_WEBHOOK_SECRET": WEBHOOK_SECRET})
    http = build_http(lambda: {}, [partner_routes(app, settings)])
    client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=http), base_url="http://example-d")
    try:
        yield Webhook(app, seen, client)
    finally:
        await client.aclose()
        await app.shutdown(timeout=5)


def _signed(body: bytes, secret: str = WEBHOOK_SECRET) -> dict[str, str]:
    return {snodra.WEBHOOK_SIGNATURE_HEADER: "sha256=" + snodra.webhook_hmac_hex(secret, body)}


async def test_a_webhook_with_the_shared_secret_applies_the_delivery_once(webhook: Webhook) -> None:
    for _ in range(2):
        response = await webhook.client.post("/partner/webhook", content=NOTIFICATION, headers=_signed(NOTIFICATION))
        assert response.status_code == 200, response.text
    assert webhook.seen == [LabelReady(shipment_id="ship-1", customer="webhook-ada")]


async def test_a_webhook_with_the_secret_header_is_accepted(webhook: Webhook) -> None:
    response = await webhook.client.post(
        "/partner/webhook", content=NOTIFICATION, headers={snodra.WEBHOOK_SECRET_HEADER: WEBHOOK_SECRET}
    )
    assert response.status_code == 200, response.text
    assert len(webhook.seen) == 1


@pytest.mark.parametrize(
    "headers",
    [_signed(NOTIFICATION, "another-secret"), _signed(b"tampered"), {}],
    ids=["another secret", "another body", "none"],
)
async def test_a_webhook_with_a_wrong_signature_is_refused(webhook: Webhook, headers: dict[str, str]) -> None:
    response = await webhook.client.post("/partner/webhook", content=NOTIFICATION, headers=headers)
    assert response.status_code == 401
    assert webhook.seen == []


@pytest.mark.parametrize("body", [b"not json", b"{}", b'{"deliveryId":"d","jobId":"ship-1"}'])
async def test_a_webhook_that_is_no_notification_is_refused(webhook: Webhook, body: bytes) -> None:
    response = await webhook.client.post("/partner/webhook", content=body, headers=_signed(body))
    assert response.status_code == 400
    assert webhook.seen == []


def _padded_notification(size: int) -> bytes:
    return NOTIFICATION + b" " * (size - len(NOTIFICATION))


async def test_a_webhook_body_at_the_limit_is_accepted(webhook: Webhook) -> None:
    body = _padded_notification(MAX_PARTNER_WEBHOOK_BODY)
    response = await webhook.client.post("/partner/webhook", content=body, headers=_signed(body))
    assert response.status_code == 200, response.text
    assert len(webhook.seen) == 1


@pytest.mark.parametrize("secret", [WEBHOOK_SECRET, "another-secret"], ids=["valid signature", "another signature"])
async def test_a_webhook_body_over_the_limit_is_refused_before_verification(webhook: Webhook, secret: str) -> None:
    body = _padded_notification(MAX_PARTNER_WEBHOOK_BODY + 1)
    response = await webhook.client.post("/partner/webhook", content=body, headers=_signed(body, secret))
    assert response.status_code == 413
    assert webhook.seen == []


def test_the_partner_translator_uses_the_delivery_id_as_its_dedupe_key() -> None:
    translated = translate_partner(
        snodra.ExternalRecord(
            source="partner.example-d.events",
            key="ship-1",
            headers={},
            payload=NOTIFICATION,
            segment="0",
            position="7",
        )
    )
    assert translated is not None
    assert translated.event == LabelReady(shipment_id="ship-1", customer="webhook-ada")
    assert translated.dedupe_key == "printed-ship-1-k:0"
    with pytest.raises(ValueError):
        notification_of(b"{}")


def test_the_partner_translator_refuses_a_malformed_record_at_once() -> None:
    record = snodra.ExternalRecord(
        source="partner.example-d.events", key=None, headers={}, payload=b"{}", segment="0", position="8"
    )
    with pytest.raises(snodra.DecodeError):
        translate_partner(record)
