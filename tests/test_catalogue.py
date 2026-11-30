"""The hubs' schema catalogue lists every contract each running service declares (contracts/messages.md, "Types":
the "Declared by" column), and the hub refused none of the service's registrations; the shared queries have every
running service as an owner, and both hubs see the same instances of each service, registered alike."""

import pytest

from conftest import SERVICES, eventually
from test_contracts import type_rows

# An instance as both hubs must see it: what it registered and which hubs it reports, not its ages or load.
STABLE_FIELDS = ("instanceId", "clientVersion", "commandTypes", "queryTypes", "sharedQueryTypes", "tags", "stale")


def declared_by(service: str) -> list[str]:
    """The types `service` declares to the hub: the commands and queries it handles, the events it consumes."""
    return [row.type for row in type_rows() if row.declared_by in (service, "all four")]


@pytest.mark.parity
def test_catalogue_lists_every_contract(service, hub, hub2):
    name, client = service
    response = client.get("/info")
    assert response.status_code == 200, response.text
    assert response.json()["rejection"] is None, response.json()["rejection"]

    types = declared_by(name)

    def listed(h) -> None:
        catalogue = h.catalogue()
        missing = [t for t in types if not any(e["type"] == t and name in e["services"] for e in catalogue)]
        assert not missing, f"{h.base_url}: no contract of {name} for {missing}"

    for h in (hub, hub2):
        eventually(lambda h=h: listed(h))


@pytest.mark.platform
def test_shared_types_have_four_owners(hub, hub2):
    shared = [row.type for row in type_rows() if row.kind.startswith("shared ")]
    assert len(shared) == 4, shared

    def owned(h) -> None:
        problems = []
        for type_ in shared:
            entry = h.type(type_)
            if entry is None:
                problems.append(f"{type_} unknown")
            elif entry["owners"] != sorted(SERVICES) or not entry["shared"]:
                problems.append(f"{type_}: owners {entry['owners']}, shared {entry['shared']}")
        assert not problems, f"{h.base_url}: {problems}; expected owners {sorted(SERVICES)}"

    for h in (hub, hub2):
        eventually(lambda h=h: owned(h))


def _as_registered(instance: dict) -> dict:
    seen = {field: instance[field] for field in STABLE_FIELDS}
    seen["connectedHubIds"] = sorted(instance["connectedHubIds"])
    seen["processors"] = sorted(p["name"] for p in instance["processors"])
    return seen


@pytest.mark.parity
def test_both_hubs_list_the_same_instances(service, hub, hub2):
    name, _ = service
    hub_ids = sorted(h.version()["hubId"] for h in (hub, hub2))

    def same() -> None:
        first = sorted((_as_registered(i) for i in hub.instances(name)), key=lambda i: i["instanceId"])
        second = sorted((_as_registered(i) for i in hub2.instances(name)), key=lambda i: i["instanceId"])
        assert first, f"{hub.base_url}: no instance of {name}"
        assert first == second, f"{name}: {hub.base_url} sees {first}, {hub2.base_url} sees {second}"
        for instance in first:
            assert instance["connectedHubIds"] == hub_ids, f"{name}: {instance['instanceId']} reports " \
                f"{instance['connectedHubIds']}, the hubs are {hub_ids}"
            assert not instance["stale"], instance

    eventually(same)
