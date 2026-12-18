"""The toys of contracts/messages.md ("The toys") as the tests check them: per owner, the command, the query, the value
field, the command's event, and the rules of the replies."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Toy:
    command: str
    query: str
    field: str
    event: str


TOYS = {
    "example-a": Toy("examples.SendGreeting", "examples.CountGreetings", "name", "examples.GreetingDelivered"),
    "example-b": Toy("examples.Shout", "examples.Reverse", "text", "examples.TextShouted"),
    "example-c": Toy("examples.RollDice", "examples.CountRolls", "player", "examples.DiceRolled"),
    "example-d": Toy("examples.FlipCoin", "examples.CountFlips", "caller", "examples.CoinFlipped"),
    "example-e": Toy("examples.CheckPalindrome", "examples.CountPalindromes", "word", "examples.PalindromeChecked"),
}


def upper_ascii(text: str) -> str:
    """Upper case as the contracts define it: ASCII `a`-`z` only."""
    return "".join(chr(ord(c) - 32) if "a" <= c <= "z" else c for c in text)


def check_command_reply(owner: str, value: str, reply: dict) -> None:
    """The reply of the owner's toy command for `value`: GreetingAccepted, Shouted, Roll, Flip or Palindrome."""
    if owner == "example-a":
        assert set(reply) == {"id", "name"}, reply
        assert reply["name"] == value, reply
        assert isinstance(reply["id"], str) and reply["id"], reply
    elif owner == "example-b":
        assert reply == {"text": upper_ascii(value)}
    elif owner == "example-c":
        assert reply == {"player": value, "value": len(value) % 6 + 1}
    elif owner == "example-e":
        assert reply == {"word": value, "palindrome": value == value[::-1]}
    else:
        assert reply == {"caller": value, "side": "heads" if len(value) % 2 == 0 else "tails"}


def check_query_reply(owner: str, value: str, reply: dict) -> None:
    """The reply of the owner's toy query for `value`, after at least one command with it: a count of at least 1, or,
    for example-b's Reverse, the reversed text (Reversed has no count)."""
    if owner == "example-b":
        assert reply == {"text": value[::-1]}
        return
    field = TOYS[owner].field
    assert set(reply) == {field, "count"}, reply
    assert reply[field] == value, reply
    assert reply["count"] >= 1, reply


def event_text(owner: str, value: str) -> str:
    """The text the owner's command event carries for `value` (TextShouted carries the shouted text)."""
    return upper_ascii(value) if owner == "example-b" else value


def check_event_payload(owner: str, value: str, payload: dict) -> bool:
    """True when `payload` is the owner's command event for `value`."""
    return payload.get(TOYS[owner].field) == event_text(owner, value)
