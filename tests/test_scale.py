"""`make scale`: several instances of one example service. The scale overlay lets Docker pick the example services' host
ports, so example-a is reached on the port Docker gave it; `make quiet` brings back one instance of each, on the usual
ports."""

import httpx
import pytest

from conftest import SERVICES, eventually
from sandbox import SCALE, compose, make

pytestmark = pytest.mark.disruptive


def _assert_instances(hubs, service: str, expected: int) -> None:
    counts = {h.base_url: len(h.instances(service)) for h in hubs}
    assert all(n == expected for n in counts.values()), f"instances of {service}: {counts}, expected {expected}"


def test_scale_two_instances(hub, hub2):
    try:
        # The tests run under `make quiet`: the schedule stays off (the scale overlay alone would turn it back on).
        make("scale", "SERVICE=example-c", "N=2", "EXAMPLES_SCHEDULE=off")
        eventually(lambda: _assert_instances((hub, hub2), "example-c", 2), timeout=60, interval=1)

        published = compose("port", "example-a", "8080", overlays=(SCALE,)).split()[0]
        url = f"http://localhost:{published.rsplit(':', 1)[1]}"

        def gathered() -> None:
            response = httpx.get(f"{url}/scatter/inventory", timeout=30.0)
            assert response.status_code == 200, response.text
            parts = [p for p in response.json()["parts"] if p["result"] is not None]
            services = sorted(p["service"] for p in parts)
            assert sorted(set(services)) == sorted(SERVICES), services
            assert services.count("example-c") == 2, services

        eventually(gathered, timeout=30, interval=1)
    finally:
        make("quiet")
    eventually(lambda: _assert_instances((hub, hub2), "example-c", 1), timeout=60, interval=1)
