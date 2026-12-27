"""The schema catalogue add-on (`snodra-catalog`) in the sandbox: it is connected to both hubs, and a breaking version of
a contract is accepted with a warning. The add-on's enforcement is its default, `warn`: the hub accepts the
registration, the catalogue's `lastCheck` of the new version says `incompatible` with the reasons, and the instance
gets an `INCOMPATIBLE` notice.

The probe services here are not example services: each test registers a type of its own (`probe.Breaking<id>`) from
the test process with the Python library, over the first hub's published gRPC port (`HUB_GRPC_PORT`, 7002), and leaves
again. The add-on keeps their history (a sandbox's `make down` removes it with the volumes)."""

import asyncio
import os
import threading
import uuid
from dataclasses import dataclass

import pytest
import snodra

from conftest import eventually

pytestmark = pytest.mark.platform

ADDON = "snodra-catalog"


def test_the_addon_is_live_on_both_hubs(hub, hub2):
    def live(h) -> None:
        names = [s["serviceName"] for s in h.services()]
        assert ADDON in names, f"{ADDON} is not registered on {h.base_url}; registered: {names}"
        state = h.catalogue_addon()["state"]
        assert state == "live", f"{h.base_url}: the catalogue add-on is {state}"

    for h in (hub, hub2):
        eventually(lambda h=h: live(h), timeout=60)


# Version 1 of the probe's payload has one required field; version 2 requires one more. Under BACKWARD (the add-on's
# default policy) the new payload version must read the old one, and a version-1 payload has no `total`.
V1 = {
    "type": "object",
    "properties": {"orderId": {"type": "string"}},
    "required": ["orderId"],
    "additionalProperties": False,
}
V2 = {
    "type": "object",
    "properties": {"orderId": {"type": "string"}, "total": {"type": "integer"}},
    "required": ["orderId", "total"],
    "additionalProperties": False,
}


def _probe(type_name: str, version: int, schema: dict, notices: list) -> snodra.App:
    @snodra.message_type(type_name, version=version, schema=schema)
    @dataclass
    class Probe:
        order_id: str

    settings = snodra.Settings(
        service_name="catalogue-probe",
        hub_address=(f"localhost:{os.environ.get('HUB_GRPC_PORT', '7002')}",),
    )
    app = snodra.App(settings, on_notice=notices.append)

    @app.command_handler
    async def handle(cmd: Probe) -> None:
        return None

    return app


class _Running:
    """A probe app running on an event loop of its own thread, so the test can poll the hubs' HTTP API meanwhile."""

    def __init__(self, app: snodra.App):
        self.app = app
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()

    def call(self, coro, timeout: float = 30.0):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def __enter__(self):
        self.call(self.app.start())
        self.call(self.app.ready(timeout=20))
        return self

    def __exit__(self, *exc):
        try:
            self.call(self.app.shutdown(5.0))
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(10)


def _entry(hub, type_name: str, version: int) -> dict | None:
    return next((e for e in hub.catalogue_entries(type_name) if e["payloadVersion"] == version), None)


def test_a_breaking_version_is_accepted_with_a_warning(hub):
    eventually(lambda: _addon_live(hub), timeout=60)
    type_name = f"probe.Breaking{uuid.uuid4().hex[:12]}"
    first_notices: list = []
    second_notices: list = []

    with _Running(_probe(type_name, 1, V1, first_notices)):
        # Version 1 is new to the add-on, and the hub records it once the registration is accepted.
        def recorded() -> None:
            entry = _entry(hub, type_name, 1)
            assert entry is not None, f"{type_name} v1 is not in the catalogue"
            assert entry["lastCheck"] is not None and entry["lastCheck"]["verdict"] == "new", entry["lastCheck"]
            versions = hub.catalogue_history(type_name)
            assert any(v["payloadVersion"] == 1 for v in versions), f"the add-on has not recorded v1: {versions}"

        eventually(recorded, timeout=30)

        with _Running(_probe(type_name, 2, V2, second_notices)) as second:
            assert second.app.rejection is None, second.app.rejection

            def warned() -> None:
                entry = _entry(hub, type_name, 2)
                assert entry is not None, f"{type_name} v2 is not in the catalogue"
                check = entry["lastCheck"]
                assert check is not None and check["verdict"] == "incompatible", check
                assert any("total" in reason for reason in check["reasons"]), check["reasons"]
                assert check["checkedAt"], check

            eventually(warned, timeout=30)

            def notified() -> None:
                kinds = [(n.kind, n.type, n.payload_version) for n in second_notices]
                assert (snodra.NoticeKind.INCOMPATIBLE, type_name, 2) in kinds, kinds

            eventually(notified, timeout=15)

    assert not first_notices, f"version 1 got notices: {first_notices}"


def _addon_live(hub) -> None:
    state = hub.catalogue_addon()["state"]
    assert state == "live", f"{hub.base_url}: the catalogue add-on is {state}"
