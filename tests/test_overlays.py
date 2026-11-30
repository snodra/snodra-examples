"""The overlays of `make quiet` and `make scale` cover every example service of compose.yaml: under compose.quiet.yaml
each one has its schedule off, under compose.scale.yaml none publishes a fixed host port.

The files are read the way compose reads them (`docker compose config`, which resolves the overlays' `!override`
tags), with the schedule and port variables unset; nothing runs."""

import json
import os

import pytest

from sandbox import QUIET, SCALE, compose

pytestmark = pytest.mark.platform


def _services(*overlays: str) -> dict[str, dict]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("EXAMPLES_SCHEDULE") and not k.endswith("_PORT")}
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
