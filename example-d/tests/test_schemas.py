"""The shared schemas (contracts/messages.md, "Which types have schema files"): every override the service declares is
the file in contracts/schemas/, byte for byte, and every file there is declared."""

from pathlib import Path

import example_d.messages  # declares the message types
import example_d.story_messages  # noqa: F401 (declares the story's message types)
from example_d.schemas import DECLARED, SCHEMAS

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "schemas"


def test_schemas_match_contracts() -> None:
    contract_files = sorted(p.name for p in CONTRACTS.glob("*.json"))
    assert contract_files, f"no schema files in {CONTRACTS}"

    declared_files: list[str] = []
    for type_name, (schema, response) in DECLARED.items():
        for path, suffix in ((schema, ".json"), (response, ".response.json")):
            if path is None:
                continue
            assert path.name == type_name + suffix, path
            assert path.read_bytes() == (CONTRACTS / path.name).read_bytes(), f"{path.name} differs from the contract"
            declared_files.append(path.name)

    assert sorted(declared_files) == contract_files
    # The toys' and the shared queries' 14 files, and the order story's 18: the sixteen events and OrderFacts' two.
    assert len(contract_files) == 32
    assert sorted(p.name for p in SCHEMAS.glob("*.json")) == contract_files
