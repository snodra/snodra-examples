"""The hubs' schema catalogue lists every contract each running service declares (contracts/messages.md, "Types":
the "Declared by" column), and the hub refused none of the service's registrations."""

import pytest

from conftest import eventually
from test_contracts import type_rows

pytestmark = pytest.mark.parity


def declared_by(service: str) -> list[str]:
    """The types `service` declares to the hub: the commands and queries it handles, the events it consumes."""
    return [row.type for row in type_rows() if row.declared_by in (service, "all four")]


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
