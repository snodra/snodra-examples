"""The partner sagas (contracts/partner.md, contracts/http.md "Partner sagas"): a greeting sent to example-a gets a
postcard, a shout sent to example-b gets a banner, printed by fake-partner, which answers by the prefix of the name.
The trigger is the service's own toy command with that prefix in its value."""

import time

import httpx
import pytest

from conftest import SERVICES, eventually, unique

pytestmark = pytest.mark.sagas

SAGAS = {"example-a": "/postcards", "example-b": "/banners"}
RUNNING = [name for name in SAGAS if name in SERVICES]

# The saga gives the partner 30 s; a `poll-` job is done after 5 s and polled every 2 s.
PRINTED_WITHIN = 40
TIMED_OUT_WITHIN = 60
# The saga's 30 s and a margin: past it, a saga has ended one way or the other.
PAST_THE_DEADLINE = 40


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


@pytest.mark.skipif("example-b" not in SERVICES, reason="example-b is not running")
def test_a_text_shouted_again_is_printed_again():
    """A banner's job id is the shouted text, so a text shouted again after its banner ended starts a new saga under the
    same job id. The partner's notification of that second print has a delivery id of its own, so the service applies
    it: the second saga ends printed too, instead of being refused as a repeated delivery and timing out."""
    path = SAGAS["example-b"]
    with httpx.Client(base_url=SERVICES["example-b"], timeout=30.0) as client:
        jobs = [_start("example-b", client, unique(mode)) for mode in ("webhook", "topic")]
        for job in jobs:
            assert _outcome(client, path, job, PRINTED_WITHIN)["status"] == "PRINTED", job
        time.sleep(1)  # the first sagas have ended

        again = [_start("example-b", client, job.removeprefix("banner-")) for job in jobs]
        assert again == jobs
        # The second sagas give the partner 30 s, like the first. A second notification refused as a repeat would end
        # them with `BannerFailed` (`TIMEOUT`), which replaces the outcome: past the deadline, PRINTED means printed.
        time.sleep(PAST_THE_DEADLINE)
        for job in jobs:
            outcome = _outcome(client, path, job, 5)
            assert (outcome["jobId"], outcome["status"]) == (job, "PRINTED"), outcome


@pytest.mark.disruptive
def test_crashing_partner_is_an_unknown_outcome(saga):
    """A `crash-` job stops the partner during the submit: the outcome is unknown, so nobody submits again by itself and
    the saga ends failed. The sandbox restarts the partner, and a `webhook-` job is printed again."""
    name, client, path = saga
    job = _start(name, client, unique("crash"))
    outcome = _outcome(client, path, job, TIMED_OUT_WITHIN)
    assert outcome["jobId"] == job, outcome
    assert outcome["status"] == "FAILED", outcome
    assert outcome["reason"] == "UNKNOWN_OUTCOME", outcome

    job = _start(name, client, unique("webhook"))
    assert _outcome(client, path, job, 90)["status"] == "PRINTED"
