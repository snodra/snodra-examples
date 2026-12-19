"""The message types example-d handles, sends, publishes and consumes (contracts/messages.md).

Messages are dataclasses; the library writes their fields in camelCase on the wire (``fail_at`` is ``failAt``). A
reply, a stream item, a subscription's initial result and its updates have no wire name of their own. Every type that
more than one service declares carries its checked-in schema as its override (:func:`example_d.schemas.shared_type`):
the five shared queries, the six toy events and the audit note. The coin toy is example-d's own, declared by no other
service, so the library generates its documents.

The neighbour's toy is sent by wire name and is not here: see :mod:`example_d.ring`.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

import snodra

from example_d.schemas import shared_type


def now() -> str:
    """The time now as an `at` is written: RFC 3339 in UTC, with milliseconds and a trailing `Z`."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


# --- The coin toy, example-d's own -------------------------------------------------------------------------------


@snodra.message_type("examples.FlipCoin")
@dataclass
class FlipCoin:
    caller: str


@dataclass
class Flip:
    caller: str
    side: str


@snodra.message_type("examples.CountFlips")
@dataclass
class CountFlips:
    caller: str


@dataclass
class FlipCount:
    caller: str
    count: int


# --- The six toy events, consumed in the default processor --------------------------------------------------------


@shared_type("examples.GreetingDelivered")
@dataclass
class GreetingDelivered:
    id: str
    name: str
    at: str


@shared_type("examples.TextShouted")
@dataclass
class TextShouted:
    text: str
    at: str


@shared_type("examples.TextReversed")
@dataclass
class TextReversed:
    text: str
    at: str


@shared_type("examples.DiceRolled")
@dataclass
class DiceRolled:
    player: str
    value: int
    at: str


@shared_type("examples.CoinFlipped")
@dataclass
class CoinFlipped:
    caller: str
    side: str
    at: str


@shared_type("examples.PalindromeChecked")
@dataclass
class PalindromeChecked:
    """Published by example-e while handling ``examples.CheckPalindrome``: ``palindrome`` is the reply's."""

    word: str
    palindrome: bool
    at: str


TOY_EVENTS = (GreetingDelivered, TextShouted, TextReversed, DiceRolled, CoinFlipped, PalindromeChecked)

# --- The shared queries, served by all five services ---------------------------------------------------------------


@shared_type("examples.Inventory", response=True)
@dataclass
class Inventory:
    item: str


@dataclass
class InventoryLevel:
    service: str
    instance: str
    item: str
    count: int
    answered: int


@shared_type("examples.Rows", response=True)
@dataclass
class Rows:
    count: int
    fail_at: int = 0


@dataclass
class Row:
    service: str
    instance: str
    n: int


@shared_type("examples.WatchCounter", response=True)
@dataclass
class WatchCounter:
    name: str


@dataclass
class Counter:
    service: str
    instance: str
    name: str
    value: int


@dataclass
class CounterChanged:
    service: str
    instance: str
    name: str
    value: int


@shared_type("examples.OpenSubscriptions", response=True)
@dataclass
class OpenSubscriptions:
    scope: str = "all"


@dataclass
class SubscriptionCount:
    service: str
    instance: str
    open: int


# --- The audit note, consumed in the audit processor ---------------------------------------------------------------


@shared_type("examples.AuditNote")
@dataclass
class AuditNote:
    key: str
    text: str
    at: str
