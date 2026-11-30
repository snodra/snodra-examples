"""The ring and the toy (contracts/http.md, "The ring and the toy"): ``POST /ring/command`` and ``GET /ring/query`` send
the neighbour's toy through the hub; ``POST /toy/command`` and ``GET /toy/query`` send this service's own
(``examples.FlipCoin``, ``examples.CountFlips``), which the library answers in-process (its default for a command, or a
query not registered as shared, that this instance handles), so the reply is this instance's.

The neighbour's types are not this service's: they are sent by wire name, each a ``snodra.RawJson`` message of its own
whose payload is one field, and the reply is read as ``RawJson``, the JSON the neighbour wrote. A sender declares
nothing to the hub, so these types have no schema to agree on.
"""

from dataclasses import asdict, dataclass
from dataclasses import field as dataclass_field
from typing import Any

import snodra
from fastapi import APIRouter, Request

from example_d.http import body_value, params
from example_d.messages import CountFlips, Flip, FlipCoin, FlipCount


def _wire_message(name: str) -> type[snodra.RawJson]:
    """A message class known by its wire name only."""
    cls = type(name.replace(".", "_"), (snodra.RawJson,), {"WIRE_NAME": name})
    return snodra.message_type(name)(cls)


@dataclass(frozen=True)
class Toy:
    """The toy of one service of the ring: its owner, the wire names of its command and query, and their one field."""

    owner: str
    command_type: str
    query_type: str
    field: str
    _command: type[snodra.RawJson] = dataclass_field(init=False, repr=False, compare=False)
    _query: type[snodra.RawJson] = dataclass_field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        # Frozen: the two message classes are set once, here.
        object.__setattr__(self, "_command", _wire_message(self.command_type))
        object.__setattr__(self, "_query", _wire_message(self.query_type))

    def command(self, value: str) -> snodra.RawJson:
        """The toy's command, ``{<field>: value}``."""
        return self._command({self.field: value})

    def query(self, value: str) -> snodra.RawJson:
        """The toy's query, ``{<field>: value}``."""
        return self._query({self.field: value})


RING = (
    Toy("example-a", "examples.SendGreeting", "examples.CountGreetings", "name"),
    Toy("example-b", "examples.Shout", "examples.Reverse", "text"),
    Toy("example-c", "examples.RollDice", "examples.CountRolls", "player"),
    Toy("example-d", "examples.FlipCoin", "examples.CountFlips", "caller"),
)
"""The four toys, in ring order (example-a → example-b → example-c → example-d → example-a)."""

OWNERS = tuple(toy.owner for toy in RING)


def toy_of(owner: str) -> Toy:
    """The toy owned by ``owner``; ``KeyError`` for a service outside the ring."""
    for toy in RING:
        if toy.owner == owner:
            return toy
    raise KeyError(owner)


def _answer(target: str, type_: str, reply: Any) -> dict[str, Any]:
    """What the ring and toy endpoints answer: the service that owns the type, the wire name sent, and the reply as
    received."""
    return {"target": target, "type": type_, "reply": reply}


def ring_routes(app: snodra.App, service: str, neighbour: str) -> APIRouter:
    router = APIRouter()
    toy = toy_of(neighbour)

    @router.post("/ring/command")
    async def ring_command(request: Request) -> dict[str, Any]:
        value = body_value(await request.body())
        reply = await app.send(toy.command(value), snodra.RawJson)
        return _answer(toy.owner, toy.command_type, reply.value)

    @router.get("/ring/query")
    async def ring_query(request: Request) -> dict[str, Any]:
        value = params(request).text("value", None)
        reply = await app.query(toy.query(value), snodra.RawJson)
        return _answer(toy.owner, toy.query_type, reply.value)

    @router.post("/toy/command")
    async def toy_command(request: Request) -> dict[str, Any]:
        value = body_value(await request.body())
        flip = await app.send(FlipCoin(caller=value), Flip)
        return _answer(service, "examples.FlipCoin", asdict(flip))

    @router.get("/toy/query")
    async def toy_query(request: Request) -> dict[str, Any]:
        value = params(request).text("value", None)
        count = await app.query(CountFlips(caller=value), FlipCount)
        return _answer(service, "examples.CountFlips", asdict(count))

    return router
