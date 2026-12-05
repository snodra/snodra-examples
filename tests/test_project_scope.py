"""The sandbox helpers' compose project, without Docker: `COMPOSE_PROJECT_NAME` scopes every make and compose call, and
the default stays `snodra-examples` when it is unset."""

import subprocess
from pathlib import Path

import sandbox

ISOLATED = "snodra-examples-isolated"
ROOT = Path(__file__).resolve().parent.parent


def test_the_helpers_never_fall_back_to_the_default_project(monkeypatch):
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", ISOLATED)
    calls: list[list[str]] = []
    monkeypatch.setattr(sandbox, "_run", lambda command, env=None: calls.append(command) or "")
    sandbox.make("down")
    sandbox.compose("down")

    assert sandbox.project() == ISOLATED
    assert calls[0][:3] == ["make", "--no-print-directory", f"PROJECT={ISOLATED}"]
    assert calls[1][:4] == ["docker", "compose", "-p", ISOLATED]
    command_text = " ".join(" ".join(call) for call in calls).replace(ISOLATED, "")
    assert "snodra-examples" not in command_text


def test_the_default_project_is_the_old_one(monkeypatch):
    """With the variable unset the constructed commands carry the default, byte for byte as before."""
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    calls: list[list[str]] = []
    monkeypatch.setattr(sandbox, "_run", lambda command, env=None: calls.append(command) or "")
    assert sandbox.project() == "snodra-examples"
    sandbox.make("down")
    sandbox.compose("down")

    assert calls[0][:3] == ["make", "--no-print-directory", "PROJECT=snodra-examples"]
    assert calls[1][:4] == ["docker", "compose", "-p", "snodra-examples"]


def test_the_make_test_targets_export_the_project():
    """A dry run of each pytest-running target carries the project into the pytest process."""
    for target in ("test", "test-all", "test-clean"):
        out = subprocess.run(
            ["make", "--no-print-directory", "-n", target, f"PROJECT={ISOLATED}"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert f"COMPOSE_PROJECT_NAME={ISOLATED}" in out, f"{target}: no COMPOSE_PROJECT_NAME in the recipe"
