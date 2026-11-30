"""A thin client of the hub's JSON API (`/api/v1/`, the dashboard's API), read-only.

Paths and fields as the server documentation describes them: `topology` (`services[]`, each `serviceName` and
`instances[]`), `types` (`types[]`, each `type`, `kind`, `owners`, `senders`, `traffic`, ...) and `catalog`
(`entries[]` for command and query contracts, `events[]` for event schemas).
"""

import httpx


class Hub:
    def __init__(self, base_url: str, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(base_url=f"{self.base_url}/api/v1/", timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str) -> dict:
        response = self._client.get(path)
        response.raise_for_status()
        return response.json()

    def services(self) -> list[dict]:
        """The services with at least one live session: `GET topology`, `services[]`."""
        return self._get("topology")["services"]

    def types(self) -> list[dict]:
        """Every type the hub knows, with owners, senders and traffic: `GET types`, `types[]`."""
        return self._get("types")["types"]

    def catalogue(self) -> list[dict]:
        """The live schema catalogue: `GET catalog`, its `entries[]` (contracts) followed by its `events[]`.

        Each item has `type` and `services`; a contract has `kind`, `payloadVersion` and `responseVersion`, an event
        has `version`.
        """
        catalog = self._get("catalog")
        return catalog["entries"] + catalog["events"]

    def instances(self, service: str) -> list[dict]:
        """The live instances of one service (`instanceId`, `commandTypes`, `queryTypes`, `processors`, ...)."""
        for entry in self.services():
            if entry["serviceName"] == service:
                return entry["instances"]
        return []

    def type(self, name: str) -> dict | None:
        """One entry of `GET types`, or None when the hub does not know the type."""
        return next((t for t in self.types() if t["type"] == name), None)
