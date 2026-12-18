"""The contracts in `contracts/` are consistent: every type that more than one service declares has its schema files,
the files are valid JSON Schema 2020-12 documents in the form the hub and the libraries expect, and the JSON examples of
`contracts/messages.md` match them. No sandbox needed.

The parser reads the table under "## Types" of `contracts/messages.md` and, for each row, the JSON blocks under the
heading its Example link points to (the comment at the top of that file says what to keep)."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

import jsonschema

CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"
SCHEMAS = CONTRACTS / "schemas"
MESSAGES_MD = CONTRACTS / "messages.md"

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
COLUMNS = ["Type", "Kind", "Owner", "Declared by", "Shared schema", "Schema files", "Example"]
KINDS = {
    "command", "query", "streaming query", "subscription query", "event",
    "shared query", "shared streaming query", "shared subscription query",
}
SERVICES = {"example-a", "example-b", "example-c", "example-d", "example-e", "all five"}
# The JSON blocks a type's section must have, by kind, besides `payload`.
RESPONSE_TAGS = {
    "command": {"reply"},
    "query": {"reply"},
    "streaming query": {"item"},
    "subscription query": {"initial", "update"},
    "shared query": {"reply"},
    "shared streaming query": {"item"},
    "shared subscription query": {"initial", "update"},
    "event": set(),
}


@dataclass(frozen=True)
class Row:
    type: str
    kind: str
    owner: str
    declared_by: str
    shared: bool
    schema_files: tuple[str, ...]
    anchor: str


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def type_rows() -> list[Row]:
    lines = MESSAGES_MD.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("|") and _cells(line) == COLUMNS)
    rows = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        cells = _cells(line)
        assert len(cells) == len(COLUMNS), line
        type_, kind, owner, declared_by, shared, files, example = cells
        assert shared in ("yes", "no"), line
        link = re.fullmatch(r"\[example\]\(#([a-z0-9_-]+)\)", example)
        assert link, f"the Example cell is not a link to a heading: {line}"
        rows.append(Row(
            type=type_.strip("`"),
            kind=kind,
            owner=owner,
            declared_by=declared_by,
            shared=shared == "yes",
            schema_files=tuple(re.findall(r"`([^`]+)`", files)),
            anchor=link.group(1),
        ))
    assert rows, "no rows in the table of contracts/messages.md"
    return rows


def shared_types_from_messages_md() -> list[str]:
    return [r.type for r in type_rows() if r.shared]


def kind_of(type_: str) -> str:
    return next(r.kind for r in type_rows() if r.type == type_)


def _slug(heading: str) -> str:
    """The anchor GitHub gives a heading: lower case, punctuation dropped, spaces to hyphens."""
    return re.sub(r"[^a-z0-9 _-]", "", heading.strip().lower()).replace(" ", "-")


def example_blocks() -> dict[str, dict[str, list]]:
    """The tagged JSON blocks (```json <tag>) of messages.md, by the anchor of the heading they are under."""
    sections: dict[str, dict[str, list]] = {}
    current = None
    block_tag, block_lines = None, []
    for line in MESSAGES_MD.read_text(encoding="utf-8").splitlines():
        if block_tag is not None:
            if line.strip() == "```":
                if current is not None:
                    sections[current].setdefault(block_tag, []).append(json.loads("\n".join(block_lines)))
                block_tag, block_lines = None, []
            else:
                block_lines.append(line)
            continue
        fence = re.fullmatch(r"```json (\w+)", line.strip())
        if fence:
            block_tag = fence.group(1)
        elif line.startswith("#"):
            current = _slug(line.lstrip("#"))
            sections.setdefault(current, {})
    return sections


def _schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def _sorted_required(doc, where: str):
    if isinstance(doc, dict):
        if "required" in doc:
            assert doc["required"] == sorted(doc["required"]), f"{where}: required is not sorted"
            assert doc["required"], f"{where}: an empty required is omitted"
        for key, value in doc.items():
            _sorted_required(value, f"{where}/{key}")
    elif isinstance(doc, list):
        for i, value in enumerate(doc):
            _sorted_required(value, f"{where}/{i}")


def _validate(schema: dict, example: dict, where: str):
    """Validates `example` and checks that it writes exactly the schema's properties (senders write every field)."""
    jsonschema.Draft202012Validator(schema).validate(example)
    assert set(example) == set(schema["properties"]), f"{where}: example fields differ from the schema's properties"


def test_every_shared_type_has_schema_files():
    rows = type_rows()
    for r in rows:
        assert r.kind in KINDS, r
        assert r.owner in SERVICES and r.declared_by in SERVICES, r
        # The rule of messages.md: a type has schema files when more than one service declares it.
        assert r.shared == (r.declared_by == "all five"), r
    for t in shared_types_from_messages_md():
        assert (SCHEMAS / f"{t}.json").is_file(), t
        if kind_of(t) != "event":
            assert (SCHEMAS / f"{t}.response.json").is_file(), t
    expected = set()
    for r in rows:
        files: tuple[str, ...] = ()
        if r.shared:
            files = (f"{r.type}.json",) if r.kind == "event" else (f"{r.type}.json", f"{r.type}.response.json")
        assert r.schema_files == files, f"{r.type}: the Schema files cell should list {files}"
        expected.update(files)
    assert {f.name for f in SCHEMAS.glob("*.json")} == expected, "a schema file no shared type names"


def test_schemas_are_valid_2020_12():
    files = sorted(SCHEMAS.glob("*.json"))
    assert files
    for f in files:
        raw = f.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"{f.name}: byte order mark"
        assert len(raw) <= 64 * 1024, f"{f.name}: over 64 KiB"
        doc = json.loads(raw.decode("utf-8"))
        assert doc["$schema"] == DRAFT_2020_12, f.name
        jsonschema.Draft202012Validator.check_schema(doc)
        if f.name.endswith(".response.json"):
            assert doc["title"] == f.name.removesuffix(".response.json") + ".Response", f.name
        else:
            assert doc["title"] == f.name.removesuffix(".json"), f.name
        assert doc["type"] == "object", f.name
        _sorted_required(doc, f.name)


def test_examples_in_messages_md_match_their_schema():
    sections = example_blocks()
    for r in type_rows():
        assert r.anchor == _slug(r.type), f"{r.type}: the Example link should be #{_slug(r.type)}"
        assert r.anchor in sections, f"{r.type}: no heading for #{r.anchor}"
        blocks = sections[r.anchor]
        wanted = {"payload"} | RESPONSE_TAGS[r.kind]
        assert set(blocks) == wanted, f"{r.type}: JSON blocks {sorted(blocks)}, expected {sorted(wanted)}"
        assert all(len(found) == 1 for found in blocks.values()), f"{r.type}: one block per tag"
        if not r.shared:
            continue
        _validate(_schema(f"{r.type}.json"), blocks["payload"][0], f"{r.type} payload")
        if r.kind == "event":
            continue
        response = _schema(f"{r.type}.response.json")
        if "initial" in wanted:
            for tag in ("initial", "update"):
                _validate(response["$defs"][tag], blocks[tag][0], f"{r.type} {tag}")
        else:
            (tag,) = wanted - {"payload"}
            _validate(response, blocks[tag][0], f"{r.type} {tag}")


STORY_EVENTS = [
    "orders.OrderPlaced", "orders.OrderConfirmed", "orders.OrderCancelled", "orders.OrderCompleted",
    "stock.StockReserved", "stock.StockReleased", "stock.StockRestocked", "stock.StockLow",
    "payments.PaymentAuthorized", "payments.PaymentDeclined", "payments.PaymentCaptured", "payments.PaymentRefunded",
    "shipping.ShipmentCreated", "shipping.ShipmentDispatched", "shipping.ShipmentDelivered", "shipping.ShipmentCancelled",
    "billing.InvoiceIssued", "billing.InvoiceVoided", "billing.CreditNoteIssued",
]


def test_the_story_is_in_the_types_table():
    rows = {r.type: r for r in type_rows()}
    for t in STORY_EVENTS:
        assert (rows[t].kind, rows[t].declared_by, rows[t].shared) == ("event", "all five", True), t
    assert len(STORY_EVENTS) == 19
    assert (rows["examples.OrderFacts"].kind, rows["examples.OrderFacts"].owner) == ("shared query", "all five")
    owners = {
        "orders": "example-a", "stock": "example-b", "payments": "example-c", "shipping": "example-d",
        "billing": "example-e",
    }
    for domain, owner in owners.items():
        kinds = sorted(r.kind for r in rows.values() if r.type.startswith(domain + ".") and r.owner == owner and not r.shared)
        assert kinds.count("query") == 1 and kinds.count("streaming query") == 1 and kinds.count("subscription query") == 1, domain
        assert kinds.count("command") >= 3, domain
    assert len(rows) == 96
    assert len(list(SCHEMAS.glob("*.json"))) == 36
