"""The coin toy (contracts/messages.md, examples.FlipCoin and examples.CountFlips), answered in-process on the in-memory
stores."""

import json

import snodra
from conftest import pending_events

from example_d.coin import Coin, register_coin, side_of
from example_d.messages import CountFlips, Flip, FlipCoin, FlipCount


async def test_flip_coin_reply_and_event(app: snodra.App, store: snodra.MemoryStore) -> None:
    register_coin(app, Coin(app))

    flip = await app.commands.send(FlipCoin(caller="abc"), Flip)

    assert flip == Flip(caller="abc", side="tails")
    events = await pending_events(store)
    assert [e.type_name for e in events] == ["examples.CoinFlipped"]
    assert events[0].key == "abc"
    payload = json.loads(events[0].payload)
    assert (payload["caller"], payload["side"]) == ("abc", "tails")
    assert payload["at"].endswith("Z")


async def test_count_flips(app: snodra.App) -> None:
    register_coin(app, Coin(app))

    assert await app.queries.send(CountFlips(caller="ada"), FlipCount) == FlipCount(caller="ada", count=0)
    await app.commands.send(FlipCoin(caller="ada"), Flip)
    await app.commands.send(FlipCoin(caller="ada"), Flip)
    await app.commands.send(FlipCoin(caller="bob"), Flip)

    assert await app.queries.send(CountFlips(caller="ada"), FlipCount) == FlipCount(caller="ada", count=2)
    assert await app.queries.send(CountFlips(caller="bob"), FlipCount) == FlipCount(caller="bob", count=1)


def test_the_side_counts_code_points() -> None:
    assert side_of("ab") == "heads"
    assert side_of("abc") == "tails"
    assert side_of("") == "heads"
    # Two code points, more bytes: len counts code points (contracts/messages.md, Conventions).
    assert side_of("é字") == "heads"
