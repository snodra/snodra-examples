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

# A service whose library's instrumentation records only the hub client's instruments (none of the event processing
# ones: `snodra_events_consumed_total`, `snodra_event_handler_duration_seconds`, `snodra_processor_*`,
# `snodra_dead_letters`, `snodra_outbox_*`) would be a strict xfail here; none of the five does any more.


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


@pytest.mark.parametrize("name", SERVICES)
def test_event_metrics_reach_grafana(prometheus, name):
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        response = client.post("/toy/command", json={"value": unique("metrics")})
        assert response.status_code == 200, response.text
    event = TOYS[name].event
    selector = f'snodra_events_consumed_total{{job="{name}", processor="default", type="{event}"}}'

    def consumed() -> None:
        assert prometheus.query(selector), \
            f"no series {selector}; {name} exports {_names(prometheus, _of_service(name))}"

    eventually(consumed, timeout=EXPORT_WAIT, interval=2.0)


def _start_partner_saga(name: str, client: httpx.Client, value: str) -> None:
    """Starts the service's partner saga: its toy on example-a and example-b, its story command on the other three."""
    if name in ("example-a", "example-b"):
        response = client.post("/toy/command", json={"value": f"webhook-{value}"})
        assert response.status_code == 200, response.text
    elif name == "example-c":
        response = client.post(
            "/payments",
            json={"paymentId": f"pay-{value}", "orderId": f"ord-{value}", "customer": f"webhook-{value}", "amount": 1},
        )
        assert response.status_code == 202, response.text
    elif name == "example-d":
        response = client.post(
            "/shipments",
            json={
                "shipmentId": f"ship-{value}",
                "orderId": f"ord-{value}",
                "customer": f"webhook-{value}",
                "sku": "widget",
                "quantity": 1,
            },
        )
        assert response.status_code == 202, response.text
    else:
        response = client.post(
            "/invoices",
            json={
                "invoiceId": f"inv-{value}",
                "orderId": f"ord-{value}",
                "paymentId": f"pay-{value}",
                "customer": f"webhook-{value}",
                "sku": "widget",
                "amount": 1,
            },
        )
        assert response.status_code == 202, response.text


def _saga_events(prometheus, name: str) -> float:
    """The sum the panel counts for one service; zero when Prometheus has no series yet."""
    result = prometheus.query(f'sum(snodra_saga_events_total{{job="{name}"}})')
    return float(result[0]["value"][1]) if result else 0.0


@pytest.mark.parametrize("name", SERVICES)
def test_saga_metrics_reach_grafana(prometheus, name):
    """Every service creates saga-event samples after one of its partner sagas handles an event: the snapshot before
    the trigger must grow, so history cannot satisfy the test."""
    before = _saga_events(prometheus, name)
    with httpx.Client(base_url=SERVICES[name], timeout=30.0) as client:
        _start_partner_saga(name, client, unique("saga"))

    def exported() -> None:
        after = _saga_events(prometheus, name)
        assert after > before, \
            f"snodra_saga_events_total{{job=\"{name}\"}} did not grow from {before} (now {after}); " \
            f"{name} exports {_names(prometheus, _of_service(name))}"

    eventually(exported, timeout=EXPORT_WAIT, interval=2.0)
