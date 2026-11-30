"""The partner as carrier (contracts/partner.md): fake-partner's ``POST /jobs`` and ``GET /jobs/{jobId}``, and the
shipment saga's two commands that call them, each an idempotent handler of this service.

example-d sends the carrier no reply target: the partner notifies nobody, and the saga learns the answer by polling
every job ("The carrier is polled" in README.md).

The partner's errors, as the saga relay reads them (contracts/partner.md, "The saga's side"): a connection never made,
a 5xx or a 429 are retryable (the relay sends the command again later); a connection that broke after the job went out
leaves the outcome unknown (the saga is told ``UNKNOWN_OUTCOME``); another 4xx is a permanent failure (``FAILED``). A
failed poll is always retryable. Each call has a connection of its own, 3 seconds to connect and 5 to read.
"""

from dataclasses import dataclass
from urllib.parse import quote

import httpx2
import snodra

from example_d.story_messages import LabelReady, PollCarrier, RequestLabel

CONNECT_TIMEOUT = 3.0
READ_TIMEOUT = 5.0
JOB_DONE = "DONE"
"""The status of a job the partner has printed: for the carrier, the label is ready."""
_TIMEOUTS = httpx2.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)
_NEVER_CONNECTED = (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout, httpx2.UnsupportedProtocol)
"""The transport errors of a request that never reached the partner."""


class PartnerRefused(Exception):
    """The partner refused the job for good (a 4xx other than 429): a permanent failure."""


@dataclass(frozen=True)
class PartnerJob:
    """The partner's view of a job (``GET /jobs/{jobId}``)."""

    job_id: str
    name: str
    status: str

    @property
    def done(self) -> bool:
        """Whether the partner has answered the job."""
        return self.status == JOB_DONE


class Partner:
    """A client of fake-partner at ``base_url`` (``PARTNER_URL``). ``transport`` replaces the network, for tests."""

    def __init__(self, base_url: str, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self._base = base_url.rstrip("/")
        self._transport = transport

    def _client(self) -> httpx2.AsyncClient:
        """A client for one call: its own connection, closed with it."""
        return httpx2.AsyncClient(transport=self._transport, timeout=_TIMEOUTS)

    async def submit(self, job_id: str, name: str, idempotency_key: str) -> None:
        """Posts the job ``{jobId, name}``, with no reply target, under ``idempotency_key`` (the partner prints once per
        key)."""
        try:
            async with self._client() as client:
                response = await client.post(
                    f"{self._base}/jobs",
                    json={"jobId": job_id, "name": name},
                    headers={"Idempotency-Key": idempotency_key},
                )
        except _NEVER_CONNECTED as error:
            raise snodra.Retryable(f"the job {job_id} did not reach the partner: {error!r}") from error
        except httpx2.TransportError as error:
            raise snodra.UnknownOutcome(f"the job {job_id} went out and no answer came: {error!r}") from error
        status = response.status_code
        if 200 <= status < 300:
            return
        if status == 429 or status >= 500:
            raise snodra.Retryable(f"the partner answered the job {job_id} {status}: {response.text[:1024]}")
        raise PartnerRefused(f"the partner refused the job {job_id}, {status}: {response.text[:1024]}")

    async def status(self, job_id: str) -> PartnerJob | None:
        """The partner's view of the job ``job_id``; ``None`` when the partner does not know it (404). Every failure is
        retryable."""
        try:
            async with self._client() as client:
                response = await client.get(f"{self._base}/jobs/{quote(job_id, safe='')}")
        except httpx2.TransportError as error:
            raise snodra.Retryable(f"polling the job {job_id}: {error!r}") from error
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise snodra.Retryable(f"polling the job {job_id}: the partner answered {response.status_code}")
        try:
            body = response.json()
            return PartnerJob(job_id=str(body["jobId"]), name=str(body["name"]), status=str(body["status"]))
        except (ValueError, KeyError, TypeError) as error:
            raise snodra.Retryable(f"polling the job {job_id}: an answer that is no job: {error!r}") from error


def register_carrier(app: snodra.App, partner: Partner) -> None:
    """Registers the shipment saga's two partner commands as idempotent handlers: the external-call record of each is
    kept under the command's ``idempotency-key`` (``<sagaId>:<seq>``, from the saga relay), so a command the relay
    sends again after a success calls the partner no more and publishes nothing more."""

    @app.idempotent_command_handler
    async def request_label(cmd: RequestLabel) -> None:
        message = snodra.current_message()
        # The adapter refused a command without the header before this body runs.
        key = message.headers[snodra.IDEMPOTENCY_KEY_HEADER] if message is not None else ""
        await partner.submit(cmd.job_id, cmd.customer, key)

    @app.idempotent_command_handler
    async def poll_carrier(cmd: PollCarrier) -> None:
        job = await partner.status(cmd.job_id)
        if job is None or not job.done:
            return
        ready = LabelReady(shipment_id=cmd.job_id, customer=job.name)
        try:
            await app.publish(ready, key=ready.shipment_id)
        except Exception as error:
            raise snodra.Retryable(f"the label of {cmd.job_id} could not be published: {error!r}") from error
