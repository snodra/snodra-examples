"""What the hubs' Types page and traffic graph show of the ring: each service sends its neighbour's toy command and
query through the hub, so every toy command and query type has its owner and, as a sender, its owner's predecessor in
the ring (and the owner itself once its own toy is sent: in the sandbox that goes through a hub too).

A service spreads its requests over the hubs it is connected to, so one request is counted by the one hub that routed
it: owners are checked on each hub, senders and requests over both (the Types page and the graph are per hub)."""

import httpx
import pytest

from conftest import NEIGHBOUR, SERVICES, eventually, unique
from toys import TOYS

pytestmark = [pytest.mark.platform, pytest.mark.ring]


def _ring(client, value: str) -> None:
    response = client.post("/ring/command", json={"value": value})
    assert response.status_code == 200, response.text
    response = client.get("/ring/query", params={"value": value})
    assert response.status_code == 200, response.text


def test_topology_edges(hub, hub2):
    # sender -> owner, for every service whose neighbour runs too.
    ring = {sender: owner for sender, owner in NEIGHBOUR.items() if sender in SERVICES and owner in SERVICES}
    assert ring, f"no service of {list(SERVICES)} has its neighbour running"
    for sender in ring:
        with httpx.Client(base_url=SERVICES[sender], timeout=30.0) as client:
            _ring(client, unique("edge"))

    def edges() -> None:
        problems = []
        types = {h.base_url: {t["type"]: t for t in h.types()} for h in (hub, hub2)}
        graphs = {h.base_url: h.graph()["edges"] for h in (hub, hub2)}
        for sender, owner in ring.items():
            for type_ in (TOYS[owner].command, TOYS[owner].query):
                senders: set[str] = set()
                for base_url, known in types.items():
                    entry = known.get(type_)
                    if entry is None:
                        problems.append(f"{base_url}: {type_} unknown")
                        continue
                    if entry["owners"] != [owner] or not entry["registered"]:
                        problems.append(f"{base_url}: {type_} owners {entry['owners']}, registered "
                                        f"{entry['registered']}; expected [{owner!r}]")
                    senders.update(entry["senders"])
                    if not any(e["role"] == "handle" and e["from"] == f"type:{type_}"
                               and e["to"] == f"service:{owner}" for e in graphs[base_url]):
                        problems.append(f"{base_url}: no handle edge {type_} -> {owner}")
                if sender not in senders:
                    problems.append(f"{type_}: senders {sorted(senders)} lack {sender}")
                requests = sum(e["count"] for g in graphs.values() for e in g
                               if e["role"] == "send" and e["from"] == f"service:{sender}" and e["to"] == f"type:{type_}")
                if requests < 1:
                    problems.append(f"{type_}: no request from {sender} on the send edge of either hub")
        assert not problems, "\n".join(problems)

    eventually(edges)
