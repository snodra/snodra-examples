"""A thin client of the hub's JSON API (`/api/v1/`, the dashboard's API), read-only.

Paths and fields as the server documentation describes them: `topology` (`services[]`, each `serviceName` and
`instances[]`), `types` (`types[]`, each `type`, `kind`, `owners`, `senders`, `traffic`, ...), `catalog`
(`entries[]` for command and query contracts, `events[]` for event schemas), `graph` (`nodes[]`, `edges[]`),
`version` (`hubId`, ...), `processors` (`services[]`, each `serviceName` and `processors[]`) and `events` (the event
browser's search: `results[]`, each a record summary with `key` and `headers`).
"""

import httpx


class Hub:
    def __init__(self, base_url: str, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(base_url=f"{self.base_url}/api/v1/", timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str, params: dict | None = None) -> dict:
        response = self._client.get(path, params=params)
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

    def catalogue_addon(self) -> dict:
        """The schema catalogue add-on as this hub sees it: `GET catalog`, its `addon` (`state` absent, live or lost,
        `uncheckedRegistrations`, `policies`, `catalogAdmin`, ...)."""
        return self._get("catalog")["addon"]

    def catalogue_entries(self, type_: str) -> list[dict]:
        """The live contracts of one command or query type: `GET catalog/{type}`, its `entries[]` (each with
        `payloadVersion`, `responseVersion`, `lifecycle` and `lastCheck`); empty when the type has none (404)."""
        response = self._client.get(f"catalog/{type_}")
        if response.status_code == 404:
            return []
        response.raise_for_status()
        return response.json()["entries"]

    def catalogue_history(self, type_: str) -> list[dict]:
        """The versions of one type the catalogue add-on recorded, in version order (one page): `GET catalog/history`,
        `versions[]` (each `type`, `kind`, `payloadVersion`, `responseVersion`, `services`, ...)."""
        return self._get("catalog/history", params={"type": type_})["versions"]

    def instances(self, service: str) -> list[dict]:
        """The live instances of one service (`instanceId`, `commandTypes`, `queryTypes`, `processors`, ...)."""
        for entry in self.services():
            if entry["serviceName"] == service:
                return entry["instances"]
        return []

    def type(self, name: str) -> dict | None:
        """One entry of `GET types`, or None when the hub does not know the type."""
        return next((t for t in self.types() if t["type"] == name), None)

    def version(self) -> dict:
        """The hub itself: `GET version` (`hubId`, `version`, `peers`, `eventBrowser`, ...)."""
        return self._get("version")

    def graph(self) -> dict:
        """The traffic graph: `GET graph`, `nodes[]` and `edges[]` (each `from`, `to`, `role` send or handle, `count`,
        ...)."""
        return self._get("graph")

    def processors(self, service: str) -> list[dict]:
        """The event processors one service reports, aggregated over its instances: `GET processors`, the
        `processors[]` of its entry in `services[]` (each `name`, `subscription`, `eventTypes`, `instancesReporting`,
        ...); empty when the service reports none."""
        for entry in self._get("processors")["services"]:
            if entry["serviceName"] == service:
                return entry["processors"]
        return []

    def events(self, **filters: str) -> dict:
        """One page of an event browser search, newest first: `GET events` with the search parameters as given
        (`type`, `key`, `from`, `service`, `limit`, ...); `results[]`, `exhausted`, `stoppedBy`, `cursor`."""
        return self._get("events", params=filters)
