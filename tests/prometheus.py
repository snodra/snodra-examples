"""A thin client of the sandbox's Prometheus as Grafana serves it, read-only: instant queries through Grafana's data
source proxy, `GET api/datasources/proxy/uid/<uid>/api/v1/query`, on the Prometheus data source that otel-lgtm
bundles (uid `prometheus`, the one the Snodra dashboards query). Grafana's anonymous access is on in the sandbox, so
nothing is presented.
"""

import httpx


class Prometheus:
    def __init__(self, grafana_url: str, datasource: str = "prometheus", timeout: float = 10.0):
        self.base_url = grafana_url.rstrip("/")
        self._client = httpx.Client(
            base_url=f"{self.base_url}/api/datasources/proxy/uid/{datasource}/api/v1/", timeout=timeout
        )

    def close(self) -> None:
        self._client.close()

    def query(self, expr: str) -> list[dict]:
        """The instant vector of `expr`: `data.result[]`, each `metric` (its labels) and `value` ([time, "value"])."""
        response = self._client.get("query", params={"query": expr})
        response.raise_for_status()
        body = response.json()
        assert body["status"] == "success", body
        return body["data"]["result"]
