"""Shared fixtures of the sandbox tests. The tests speak HTTP: to the example services and to the hubs' JSON API
(and test_catalogue_addon.py registers probe services over gRPC with the Python library).

Environment:
  EXAMPLE_A_URL ... EXAMPLE_E_URL   the services' base URLs (default http://localhost:8091 ... 8094, 8096)
  EXAMPLES_SERVICES                 the services that run, comma-separated (default all five)
  HUB_URL, HUB2_URL                 the hubs' HTTP base URLs (default http://localhost:7001 and 7011)
  GRAFANA_URL                       Grafana's base URL (default http://localhost:<GRAFANA_PORT>, GRAFANA_PORT 3000)
  COMPOSE_PROJECT_NAME              the compose project the sandbox helpers and `test_clean` act on (default
                                    snodra-examples); an isolated run sets it, with the same *_PORT values as make
  EXAMPLES_THROUGH_HUB              the services' through-hub mode for the sandbox commands the tests run (make up,
                                    make quiet, make scale); unset: the mode the running services report in GET /info

Some assertions hold only while every command and query goes through a hub (`through_hub()`, from GET /info's
`throughHub`); with EXAMPLES_THROUGH_HUB=false they are relaxed or skipped, each where it is made.
"""

import os
import time
import uuid

import httpx
import pytest

from hub import Hub
from prometheus import Prometheus

DEFAULT_URLS = {
    "example-a": "http://localhost:8091",
    "example-b": "http://localhost:8092",
    "example-c": "http://localhost:8093",
    "example-d": "http://localhost:8094",
    "example-e": "http://localhost:8096",
}

NEIGHBOUR = {
    "example-a": "example-b", "example-b": "example-c", "example-c": "example-d", "example-d": "example-e",
    "example-e": "example-a",
}

MARKERS = {
    "parity": "the behaviour every example service has in common",
    "platform": "what the hubs and Grafana show of the running services, checked once for all of them",
    "ring": "calls between neighbours: needs the neighbour running too",
    "sagas": "the sagas that talk to fake-partner",
    "story": "the order story: the five domains and whole orders",
    "schedule": "the built-in schedule (recreates the example services with a fast schedule, then makes the sandbox quiet)",
    "disruptive": "stops, scales or recreates containers",
    "clean": "brings the sandbox down (make test-clean)",
}


def _env_name(service: str) -> str:
    return service.upper().replace("-", "_") + "_URL"


def _services() -> dict[str, str]:
    wanted = [s.strip() for s in os.environ.get("EXAMPLES_SERVICES", ",".join(DEFAULT_URLS)).split(",") if s.strip()]
    unknown = [s for s in wanted if s not in DEFAULT_URLS]
    if unknown:
        raise ValueError(f"EXAMPLES_SERVICES: unknown service(s) {unknown}; known: {list(DEFAULT_URLS)}")
    return {name: os.environ.get(_env_name(name), DEFAULT_URLS[name]).rstrip("/") for name in wanted}


SERVICES = _services()


def through_hub() -> bool:
    """Whether every running service sends every command and query through a hub, its own types' too (`throughHub` of
    `GET /info`); a service that does not answer counts as through a hub, the sandbox's default."""
    modes = []
    for url in SERVICES.values():
        try:
            response = httpx.get(f"{url}/info", timeout=5.0)
            modes.append(response.json().get("throughHub", True) if response.status_code == 200 else True)
        except (httpx.HTTPError, ValueError):
            modes.append(True)
    return all(modes)


def pytest_configure(config):
    for name, description in MARKERS.items():
        config.addinivalue_line("markers", f"{name}: {description}")
    # The make and compose calls of the tests keep the mode the sandbox runs in (make test passes it already).
    if not os.environ.get("EXAMPLES_THROUGH_HUB", "").strip():
        os.environ["EXAMPLES_THROUGH_HUB"] = "true" if through_hub() else "false"


def eventually(fn, timeout: float = 20.0, interval: float = 0.25):
    """Calls `fn` until it returns without an AssertionError and returns its result; re-raises the last one after
    `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return fn()
        except AssertionError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(interval)


def unique(prefix: str) -> str:
    """A value no other test run uses: `<prefix>-` and 12 lower-case hex digits (ASCII, so upper-casing and reversing
    it are plain)."""
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


@pytest.fixture(params=list(SERVICES), ids=list(SERVICES))
def service(request):
    name = request.param
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        yield name, client


@pytest.fixture(scope="session")
def hub():
    client = Hub(os.environ.get("HUB_URL", "http://localhost:7001"))
    yield client
    client.close()


@pytest.fixture(scope="session")
def hub2():
    client = Hub(os.environ.get("HUB2_URL", "http://localhost:7011"))
    yield client
    client.close()


@pytest.fixture(scope="session")
def prometheus():
    grafana = os.environ.get("GRAFANA_URL") or f"http://localhost:{os.environ.get('GRAFANA_PORT', '3000')}"
    client = Prometheus(grafana)
    yield client
    client.close()
