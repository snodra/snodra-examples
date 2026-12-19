"""The ring (contracts/http.md, "The ring and the toy"): the other services' toys, sent by wire name with a payload of
one field; example-d's own toy keeps its dataclasses and has no wire-name class."""

import json

import pytest
import snodra

from example_d import messages, ring
from example_d.coin import Coin, register_coin
from example_d.messages import CountFlips, Flip, FlipCoin, FlipCount
from example_d.ring import RING, WIRE_MESSAGES, ring_routes, toy_of, wire_command, wire_query


def test_the_ring_is_the_five_toys_in_order() -> None:
    assert [toy.owner for toy in RING] == ["example-a", "example-b", "example-c", "example-d", "example-e"]
    assert toy_of("example-a").command_type == "examples.SendGreeting"
    assert toy_of("example-a").query_type == "examples.CountGreetings"
    assert toy_of("example-e").field == "word"
    assert toy_of("example-d").field == "caller"
    with pytest.raises(KeyError):
        toy_of("example-f")


def test_a_wire_message_is_its_one_field() -> None:
    codec = snodra.JsonCodec()
    command = wire_command(toy_of("example-a"), "Ada")
    query = wire_query(toy_of("example-b"), "Ada")

    assert json.loads(codec.encode(command)) == {"name": "Ada"}
    assert json.loads(codec.encode(query)) == {"text": "Ada"}
    assert type(command).WIRE_NAME == "examples.SendGreeting"
    assert type(query).WIRE_NAME == "examples.Reverse"


def test_only_the_other_services_toys_have_wire_name_classes() -> None:
    assert sorted(WIRE_MESSAGES) == [
        "examples.CheckPalindrome",
        "examples.CountGreetings",
        "examples.CountPalindromes",
        "examples.CountRolls",
        "examples.Reverse",
        "examples.RollDice",
        "examples.SendGreeting",
        "examples.Shout",
    ]
    own = toy_of("example-d")
    for name in (own.command_type, own.query_type):
        assert name not in WIRE_MESSAGES
    with pytest.raises(KeyError):
        wire_command(own, "abc")
    with pytest.raises(KeyError):
        wire_query(own, "abc")
    # Nothing in the ring module is a wire-name class of example-d's own types.
    assert not [
        value
        for value in vars(ring).values()
        if isinstance(value, type)
        and issubclass(value, snodra.RawJson)
        and getattr(value, "WIRE_NAME", None) in (own.command_type, own.query_type)
    ]


async def test_the_own_toy_is_answered_in_process_with_its_dataclasses(
    app: snodra.App, store: snodra.MemoryStore
) -> None:
    # Both modules imported together (ring first, above): the toy is still the dataclasses of messages.
    assert messages.FlipCoin is FlipCoin
    register_coin(app, Coin(app))

    flip = await app.commands.send(FlipCoin(caller="abcd"), Flip)
    count = await app.queries.send(CountFlips(caller="abcd"), FlipCount)

    assert type(flip) is Flip and flip == Flip(caller="abcd", side="heads")
    assert type(count) is FlipCount and count == FlipCount(caller="abcd", count=1)


def test_example_d_is_not_its_own_neighbour(app: snodra.App) -> None:
    with pytest.raises(ValueError, match="own neighbour"):
        ring_routes(app, "example-d", "example-d")
