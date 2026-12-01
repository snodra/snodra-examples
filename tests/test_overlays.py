"""The overlays of `make quiet` and `make scale` cover every example service of compose.yaml: under compose.quiet.yaml
each one has its schedule off, under compose.scale.yaml none publishes a fixed host port. And by default every example
service sends every command and query through a hub, its own types' too (EXAMPLES_THROUGH_HUB).

The files are read the way compose reads them (`docker compose config`, which resolves the overlays' `!override`
tags), with the schedule, through-hub and port variables unset; nothing runs."""

import json
import os

import pytest

from sandbox import QUIET, SCALE, compose

pytestmark = pytest.mark.platform


def _services(*overlays: str) -> dict[str, dict]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("EXAMPLES_SCHEDULE", "EXAMPLES_THROUGH_HUB")) and not k.endswith("_PORT")}
    config = json.loads(compose("config", "--format", "json", overlays=overlays, env=env))
    return {name: service for name, service in config["services"].items() if name.startswith("example-")}


def test_every_example_service_has_an_entry_in_each_overlay():
    base = _services()
    assert base, "compose.yaml defines no example service"
    quiet = _services(QUIET)
    scale = _services(SCALE)
    problems = []
    for name, service in base.items():
        if service["environment"].get("EXAMPLES_SCHEDULE") != "on":
            problems.append(f"{name}: the schedule is not on by default in compose.yaml")
        if quiet[name]["environment"].get("EXAMPLES_SCHEDULE") != "off":
            problems.append(f"{name}: no entry in {QUIET} (its schedule stays on)")
        if any(port.get("published") for port in scale[name].get("ports", [])):
            problems.append(f"{name}: no entry in {SCALE} (it publishes {scale[name]['ports']})")
    assert not problems, "\n".join(problems)


# The library setting behind EXAMPLES_THROUGH_HUB, by service (Spring's environment form for example-a's
# snodra.messaging.hub.always-route-through-hub).
THROUGH_HUB = {
    "example-a": "SNODRA_MESSAGING_HUB_ALWAYSROUTETHROUGHHUB",
    "example-b": "SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB",
    "example-c": "SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB",
    "example-d": "SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB",
}


def test_every_example_service_routes_through_the_hub_by_default():
    base = _services()
    problems = [f"{name}: {THROUGH_HUB.get(name)} is {service['environment'].get(THROUGH_HUB.get(name))!r}"
                for name, service in base.items()
                if service["environment"].get(THROUGH_HUB.get(name)) != "true"]
    assert not problems, "\n".join(problems)
