"""What Grafana shows: the metrics of every example service and of both hubs reach the sandbox's Prometheus, which the
Snodra dashboards (infra/grafana/dashboards/) query. A service's series carry its name as `job` (and `service_name`),
the OTLP resource's `service.name`; a hub's series carry `job="snodra-server"` and its hub id as `instance`.

Everything exports over OTLP on an interval (5 s in the sandbox), so the tests wait."""

import httpx
import pytest

from conftest import SERVICES, eventually, unique
from toys import TOYS

pytestmark = pytest.mark.platform

# How long a series may take to appear: a few export intervals, and Prometheus's ingestion.
EXPORT_WAIT = 90.0

# The released libraries whose instrumentation records only the hub client's instruments
# (`snodra_hub_client_*`), none of the event processing ones (`snodra_events_consumed_total`,
# `snodra_event_handler_duration_seconds`, `snodra_processor_*`, `snodra_dead_letters`, `snodra_outbox_*`).
NO_EVENT_METRICS = {
    "example-c": "snodra-messaging-go/observability v0.12.1 records no event processing metrics",
    "example-d": "snodra-messaging-observability 0.12.3 (Python) records no event processing metrics",
}
# A case that is expected to fail waits less: six export intervals show that nothing is coming.
NO_EVENT_METRICS_WAIT = 30.0


def _names(prometheus, selector: str) -> list[str]:
    return sorted(r["metric"]["__name__"] for r in prometheus.query(f"group by (__name__) ({selector})"))


def _of_service(name: str) -> str:
    """Every Snodra library series of the service `name`."""
    return f'{{__name__=~"snodra_.+", job="{name}"}}'


def test_metrics_reach_grafana(prometheus, hub, hub2):
    hubs = {h.base_url: h.version()["hubId"] for h in (hub, hub2)}

    def exported() -> None:
        missing = [f"{name} (job={name!r})" for name in SERVICES if not _names(prometheus, _of_service(name))]
        missing += [f"hub {url} (instance={hub_id!r})" for url, hub_id in hubs.items()
                    if not _names(prometheus, f'{{__name__=~"snodra_server_.+", job="snodra-server", '
                                              f'instance="{hub_id}"}}')]
        assert not missing, f"no Snodra metric series in Prometheus for {missing}"

    eventually(exported, timeout=EXPORT_WAIT, interval=2.0)


@pytest.mark.parametrize("name", [
    pytest.param(name, marks=pytest.mark.xfail(reason=NO_EVENT_METRICS[name], strict=True, raises=AssertionError))
    if name in NO_EVENT_METRICS else name
    for name in SERVICES
])
def test_event_metrics_reach_grafana(prometheus, name):
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        response = client.post("/toy/command", json={"value": unique("metrics")})
        assert response.status_code == 200, response.text
    event = TOYS[name].event
    selector = f'snodra_events_consumed_total{{job="{name}", processor="default", type="{event}"}}'

    def consumed() -> None:
        assert prometheus.query(selector), \
            f"no series {selector}; {name} exports {_names(prometheus, _of_service(name))}"

    wait = NO_EVENT_METRICS_WAIT if name in NO_EVENT_METRICS else EXPORT_WAIT
    eventually(consumed, timeout=wait, interval=2.0)
