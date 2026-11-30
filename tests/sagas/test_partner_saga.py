"""The partner sagas (contracts/partner.md, contracts/http.md "Partner sagas"): a greeting sent to example-a gets a
postcard, a shout sent to example-b gets a banner, printed by fake-partner, which answers by the prefix of the name.
The trigger is the service's own toy command with that prefix in its value."""

import httpx
import pytest

from conftest import SERVICES, eventually, unique

pytestmark = pytest.mark.sagas

SAGAS = {"example-a": "/postcards", "example-b": "/banners"}
RUNNING = [name for name in SAGAS if name in SERVICES]

# The saga gives the partner 30 s; a `poll-` job is done after 5 s and polled every 2 s.
PRINTED_WITHIN = 40
TIMED_OUT_WITHIN = 60


@pytest.fixture(params=RUNNING, ids=RUNNING)
def saga(request):
    """The saga's service (example-a or example-b, of those running), its client and the path of its outcomes."""
    name = request.param
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        yield name, client, SAGAS[name]


def _start(name: str, client, value: str) -> str:
    """Sends the toy command that starts the saga; returns the job id."""
    response = client.post("/toy/command", json={"value": value})
    assert response.status_code == 200, response.text
    if name == "example-a":
        return response.json()["reply"]["id"]  # the greeting's id
    return f"banner-{value}"  # the shouted text in lower case; the values are lower-case ASCII already


def _outcome(client, path: str, job: str, within: float) -> dict:
    """Waits until the saga of `job` has ended (404 while it is in flight) and returns its outcome."""

    def ended() -> dict:
        response = client.get(f"{path}/{job}")
        assert response.status_code == 200, f"{path}/{job}: {response.status_code} {response.text}"
        return response.json()

    return eventually(ended, timeout=within, interval=0.5)


@pytest.mark.parametrize("mode", ["webhook", "topic", "poll"])
def test_partner_job_is_printed(saga, mode):
    name, client, path = saga
    job = _start(name, client, unique(mode))
    outcome = _outcome(client, path, job, PRINTED_WITHIN)
    assert outcome["jobId"] == job, outcome
    assert outcome["status"] == "PRINTED", outcome
    if name == "example-a":
        assert outcome["reason"] is None, outcome
    else:
        assert "reason" not in outcome, outcome


def test_silent_partner_times_out(saga):
    name, client, path = saga
    job = _start(name, client, unique("silent"))
    outcome = _outcome(client, path, job, TIMED_OUT_WITHIN)
    assert outcome["jobId"] == job, outcome
    assert outcome["status"] == "FAILED", outcome
    assert outcome["reason"] == "TIMEOUT", outcome
