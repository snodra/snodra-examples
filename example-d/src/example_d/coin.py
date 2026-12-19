"""The coin toy (contracts/messages.md, examples.FlipCoin and examples.CountFlips), example-d's own.

``examples.FlipCoin{caller}`` replies ``Flip{caller, side}``, ``side`` ``heads`` when ``len(caller)`` (code points) is
even and ``tails`` otherwise, counts one flip for ``caller`` and publishes ``examples.CoinFlipped`` keyed by ``caller``.
``examples.CountFlips{caller}`` replies how many flips for ``caller`` this instance handled. The counts are in memory,
per instance.
"""

from collections import Counter

import snodra

from example_d.messages import CoinFlipped, CountFlips, Flip, FlipCoin, FlipCount, now


def side_of(caller: str) -> str:
    """The side a flip of ``caller`` shows: Python's ``len`` counts code points."""
    return "heads" if len(caller) % 2 == 0 else "tails"


class Coin:
    """This instance's flips, and the handlers of the toy."""

    def __init__(self, app: snodra.App) -> None:
        self._app = app
        self._flips: Counter[str] = Counter()

    async def flip(self, command: FlipCoin) -> Flip:
        side = side_of(command.caller)
        # The outbox entry commits on its own (no transaction of the service's is bound): the relay publishes it.
        await self._app.events.publish(CoinFlipped(caller=command.caller, side=side, at=now()), key=command.caller)
        self._flips[command.caller] += 1
        return Flip(caller=command.caller, side=side)

    async def count(self, query: CountFlips) -> FlipCount:
        return FlipCount(caller=query.caller, count=self._flips[query.caller])


def register_coin(app: snodra.App, coin: Coin) -> None:
    """Registers the toy's command and query handlers. Neither is shared, so with the library's default this instance
    answers its own requests in-process (``/toy/*``; through a hub in the sandbox) and its neighbour's through the
    hub."""

    @app.command_handler
    async def flip_coin(command: FlipCoin) -> Flip:
        return await coin.flip(command)

    @app.query_handler
    async def count_flips(query: CountFlips) -> FlipCount:
        return await coin.count(query)
