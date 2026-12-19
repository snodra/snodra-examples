"""The shared schemas (contracts/messages.md, "Which types have schema files"): the library's contracts carry the
checked-in files structurally, the embedded copies are byte-identical, and every file there is declared."""

import json
from pathlib import Path

import snodra

from example_d.audit import Audit, register_audit
from example_d.coin import Coin, register_coin
from example_d.events import EventsSeen, register_events
from example_d.facts import register_facts
from example_d.partner import Partner, register_carrier, register_partner_topic
from example_d.schemas import DECLARED, SCHEMAS
from example_d.shared import Shared, register_shared
from example_d.shipment_saga import register_shipment_saga
from example_d.shipments import Shipments, register_shipments

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "schemas"


class _PartnerTopic:
    """The provider shape register_partner_topic needs; it is never subscribed."""

    name = "partner"

    @property
    def source(self) -> str:
        return "partner.test"

    @property
    def subscription(self) -> str:
        return "example-d.external.partner"

    async def subscribe(self) -> None:
        raise NotImplementedError


def declared_app() -> snodra.App:
    """Every handler the service has, registered but not started: contracts read the registrations, not a hub."""
    app = snodra.App(
        snodra.Settings(service_name="example-d", hub_address=("127.0.0.1:1",)),
        store=snodra.MemoryStore(),
        event_store=snodra.MemoryEventStore(),
    )
    shipments = Shipments()
    register_coin(app, Coin(app))
    register_shared(app, Shared("example-d", "test"))
    register_shipments(app, shipments)
    register_carrier(app, Partner("http://carrier.test", "http://example-d:8080/partner/webhook", "partner.test"))
    register_partner_topic(app, _PartnerTopic())
    register_shipment_saga(app, shipments)
    register_facts(app, "example-d", "test", shipments)
    register_events(app, EventsSeen(), shipments)
    register_audit(app, Audit())
    return app


def test_schemas_match_contracts() -> None:
    contract_files = sorted(p.name for p in CONTRACTS.glob("*.json"))
    assert contract_files, f"no schema files in {CONTRACTS}"

    contracts = declared_app().contracts()
    messages = {contract.type: contract for contract in contracts.messages}
    events = {contract.type: contract for contract in contracts.events}

    declared_files: list[str] = []
    for type_name, (schema, response) in DECLARED.items():
        for path, suffix in ((schema, ".json"), (response, ".response.json")):
            if path is None:
                continue
            assert path.name == type_name + suffix, path
            assert (SCHEMAS / path.name).read_bytes() == (CONTRACTS / path.name).read_bytes(), (
                f"{path.name} differs from the embedded copy"
            )
            expected = json.loads((CONTRACTS / path.name).read_bytes())
            if type_name in messages:
                actual = (
                    messages[type_name].response_schema if suffix == ".response.json" else messages[type_name].schema
                )
            else:
                assert type_name in events, f"{type_name} has no contract"
                actual = events[type_name].schema
            assert actual == expected, f"{path.name} differs from the library's contract"
            declared_files.append(path.name)

    assert sorted(declared_files) == contract_files
    # The toys' and the shared queries' 15 files (the six toy events' and OrderFacts' two among them), and the order
    # story's 21: the nineteen events and the two invoice queries' none — every story event has one file.
    assert len(contract_files) == 36
    assert sorted(p.name for p in SCHEMAS.glob("*.json")) == contract_files
