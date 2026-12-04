"""`make down` leaves nothing of the compose project behind. Brings the sandbox down: run it with `make test-clean`."""

import subprocess
from pathlib import Path

import pytest

import sandbox

pytestmark = pytest.mark.clean

ROOT = str(Path(__file__).resolve().parent.parent)
PROJECT_LABEL = f"label=com.docker.compose.project={sandbox.project()}"


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout


def test_down_leaves_nothing():
    sandbox.make("down")
    for kind in ("ps -aq", "volume ls -q", "network ls -q"):
        out = docker(*kind.split(), "--filter", PROJECT_LABEL)
        assert out.strip() == "", f"docker {kind} still lists: {out.split()}"
