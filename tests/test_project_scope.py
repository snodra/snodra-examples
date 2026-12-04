"""The sandbox helpers' compose project, without Docker: `COMPOSE_PROJECT_NAME` scopes every make and compose call, and
the default stays `snodra-examples` when it is unset."""

import sandbox

ISOLATED = "snodra-examples-isolated"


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
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    assert sandbox.project() == "snodra-examples"
