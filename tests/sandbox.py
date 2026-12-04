"""The sandbox as the tests drive it: the Makefile's targets, and `docker compose` on the sandbox's compose project only
(never a container, volume or network of another project).

`make` runs with the tests' environment, so the host ports the sandbox was started with must be in it: `make test`
exports them; a direct `uv run pytest` needs the same `*_PORT` variables as `make up` had (and the `*_URL` ones).
The compose project is `COMPOSE_PROJECT_NAME` (default `snodra-examples`); a direct run on another project sets it and
the helper passes it to every `make` call, so a test that recreates the sandbox never touches the default project."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = "infra/compose.yaml"
QUIET = "infra/compose.quiet.yaml"
SCALE = "infra/compose.scale.yaml"


def project() -> str:
    """The compose project every helper call targets: `COMPOSE_PROJECT_NAME`, or the default."""
    return os.environ.get("COMPOSE_PROJECT_NAME", "snodra-examples")


def _run(command: list[str], env: dict[str, str] | None = None) -> str:
    done = subprocess.run(command, check=False, cwd=ROOT, env=env, capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(command)} failed ({done.returncode}):\n{done.stdout}{done.stderr}")
    return done.stdout


def make(*args: str, **env: str | None) -> str:
    """Runs `make <args>` at the repository root; `env` sets variables (None: unsets them) for that run only."""
    environ = dict(os.environ)
    for name, value in env.items():
        if value is None:
            environ.pop(name, None)
        else:
            environ[name] = value
    return _run(["make", "--no-print-directory", f"PROJECT={project()}", *args], environ)


def compose(*args: str, overlays: tuple[str, ...] = (), env: dict[str, str] | None = None) -> str:
    """Runs `docker compose` on the sandbox's project with compose.yaml and `overlays`."""
    files = [COMPOSE_FILE, *overlays]
    return _run(["docker", "compose", "-p", project(), *[a for f in files for a in ("-f", f)], *args], env)
