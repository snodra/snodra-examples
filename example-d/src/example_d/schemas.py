"""The shared schemas (contracts/messages.md, "Which types have schema files").

A type that more than one service declares has a checked-in schema in contracts/schemas/, and every service declares
it as its override, byte for byte. This package carries copies of those files in ``schemas/`` (the image's build and
the tests refuse copies that drifted), and :func:`shared_type` is ``snodra.message_type`` with them as ``schema=`` and,
for a request type, ``response_schema=``. The library sends an override file as written. :data:`WIRE_NAMES` keeps each
declared class's wire name, for what records an event by its type.
"""

from collections.abc import Callable
from pathlib import Path

import snodra

SCHEMAS = Path(__file__).resolve().parent / "schemas"
"""The copies of contracts/schemas/."""

DECLARED: dict[str, tuple[Path, Path | None]] = {}
"""Every override this service declares: the type's payload (or event) document and its response document."""

WIRE_NAMES: dict[type, str] = {}
"""The wire name of every class declared with :func:`shared_type`."""


def shared_type[T](name: str, *, response: bool = False) -> Callable[[type[T]], type[T]]:
    """``@snodra.message_type(name)`` with the type's checked-in schema, ``<name>.json``, and with ``response`` its
    ``<name>.response.json`` (the reply, the stream item, or a subscription's initial result and update together)."""
    schema = SCHEMAS / f"{name}.json"
    response_schema = SCHEMAS / f"{name}.response.json" if response else None
    DECLARED[name] = (schema, response_schema)
    declare = snodra.message_type(name, schema=schema, response_schema=response_schema)

    def register(cls: type[T]) -> type[T]:
        WIRE_NAMES[cls] = name
        return declare(cls)

    return register
