"""The ring (contracts/http.md, "The ring and the toy"): the neighbour's toy, sent by wire name with a payload of one
field."""

import json

import pytest
import snodra

from example_d.ring import RING, toy_of


def test_the_ring_is_the_four_toys_in_order() -> None:
    assert [toy.owner for toy in RING] == ["example-a", "example-b", "example-c", "example-d"]
    assert toy_of("example-a").command_type == "examples.SendGreeting"
    assert toy_of("example-a").query_type == "examples.CountGreetings"
    assert toy_of("example-d").field == "caller"
    with pytest.raises(KeyError):
        toy_of("example-e")


def test_a_wire_message_is_its_one_field() -> None:
    codec = snodra.JsonCodec()
    command = toy_of("example-a").command("Ada")
    query = toy_of("example-b").query("Ada")

    assert json.loads(codec.encode(command)) == {"name": "Ada"}
    assert json.loads(codec.encode(query)) == {"text": "Ada"}
    assert type(command).WIRE_NAME == "examples.SendGreeting"
    assert type(query).WIRE_NAME == "examples.Reverse"
