"""The ring and the toy (contracts/http.md, "The ring and the toy"): ``POST /ring/command`` and ``GET /ring/query`` send
the neighbour's toy through the hub; ``POST /toy/command`` and ``GET /toy/query`` send this service's own
(``examples.FlipCoin``, ``examples.CountFlips``), which the library answers in-process (its default for a command, or a
query not registered as shared, that this instance handles), so the reply is this instance's.

The other services' types are not this service's: they are sent by wire name, each a ``snodra.RawJson`` message of its
own whose payload is one field, and the reply is read as ``RawJson``, the JSON the neighbour wrote. A sender declares
nothing to the hub, so these types have no schema to agree on. example-d's own toy has its dataclasses in
:mod:`example_d.messages` and no wire-name class: one class per wire name in the process.
"""

from dataclasses import asdict, dataclass
from typing import Any

import snodra
from fastapi import APIRouter, Request

from example_d.http import body_value, params
from example_d.messages import CountFlips, Flip, FlipCoin, FlipCount

OWNER = "example-d"
"""The service whose toy this process owns (``coin.py``)."""


@dataclass(frozen=True)
class Toy:
    """The toy of one service of the ring: its owner, the wire names of its command and query, and their one field."""

    owner: str
    command_type: str
    query_type: str
    field: str


RING = (
    Toy("example-a", "examples.SendGreeting", "examples.CountGreetings", "name"),
    Toy("example-b", "examples.Shout", "examples.Reverse", "text"),
    Toy("example-c", "examples.RollDice", "examples.CountRolls", "player"),
    Toy(OWNER, "examples.FlipCoin", "examples.CountFlips", "caller"),
)
"""The four toys, in ring order (example-a → example-b → example-c → example-d → example-a)."""


def toy_of(owner: str) -> Toy:
    """The toy owned by ``owner``; ``KeyError`` for a service outside the ring."""
    for toy in RING:
        if toy.owner == owner:
            return toy
    raise KeyError(owner)


def _wire_message(name: str) -> type[snodra.RawJson]:
    """A message class known by its wire name only."""
    cls = type(name.replace(".", "_"), (snodra.RawJson,), {"WIRE_NAME": name})
    return snodra.message_type(name)(cls)


WIRE_MESSAGES: dict[str, type[snodra.RawJson]] = {
    name: _wire_message(name) for toy in RING if toy.owner != OWNER for name in (toy.command_type, toy.query_type)
}
"""The wire-name classes of the toys of the three other services, by wire name."""


def wire_command(toy: Toy, value: str) -> snodra.RawJson:
    """The command of another service's toy, ``{<field>: value}``; ``KeyError`` for example-d's own."""
    return WIRE_MESSAGES[toy.command_type]({toy.field: value})


def wire_query(toy: Toy, value: str) -> snodra.RawJson:
    """The query of another service's toy, ``{<field>: value}``; ``KeyError`` for example-d's own."""
    return WIRE_MESSAGES[toy.query_type]({toy.field: value})


def _answer(target: str, type_: str, reply: Any) -> dict[str, Any]:
    """What the ring and toy endpoints answer: the service that owns the type, the wire name sent, and the reply as
    received."""
    return {"target": target, "type": type_, "reply": reply}


def ring_routes(app: snodra.App, service: str, neighbour: str) -> APIRouter:
    """The ring and toy routes; ``neighbour`` is another service of the ring (``ValueError`` for example-d itself, whose
    toy has no wire-name class)."""
    if neighbour == OWNER:
        raise ValueError(f"{OWNER} is not its own neighbour")
    router = APIRouter()
    toy = toy_of(neighbour)

    @router.post("/ring/command")
    async def ring_command(request: Request) -> dict[str, Any]:
        value = body_value(await request.body())
        reply = await app.send(wire_command(toy, value), snodra.RawJson)
        return _answer(toy.owner, toy.command_type, reply.value)

    @router.get("/ring/query")
    async def ring_query(request: Request) -> dict[str, Any]:
        value = params(request).text("value", None)
        reply = await app.query(wire_query(toy, value), snodra.RawJson)
        return _answer(toy.owner, toy.query_type, reply.value)

    @router.post("/toy/command")
    async def toy_command(request: Request) -> dict[str, Any]:
        value = body_value(await request.body())
        flip = await app.send(FlipCoin(caller=value), Flip)
        return _answer(service, toy_of(OWNER).command_type, asdict(flip))

    @router.get("/toy/query")
    async def toy_query(request: Request) -> dict[str, Any]:
        value = params(request).text("value", None)
        count = await app.query(CountFlips(caller=value), FlipCount)
        return _answer(service, toy_of(OWNER).query_type, asdict(count))

    return router
