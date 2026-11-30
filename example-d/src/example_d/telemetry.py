"""Metrics over OTLP/gRPC: the library's observability package (``snodra_observability``) records on the meter
provider this file builds with the OpenTelemetry SDK when ``SNODRA_OTLP_ENDPOINT`` is set. The export interval is the
SDK's ``OTEL_METRIC_EXPORT_INTERVAL`` (60 s by default; 5 s in the sandbox, so Grafana sees traffic within seconds).
"""

from collections.abc import Callable

import snodra
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from snodra_observability import Observability


def init_metrics(
    service: str, instance: str, endpoint: str | None
) -> tuple[snodra.Telemetry | None, Callable[[], None]]:
    """The library's telemetry on an OTLP meter provider for ``endpoint``, and the provider's shutdown. With no
    endpoint there are no metrics: ``None`` and a shutdown that does nothing."""
    if endpoint is None:
        return None, lambda: None
    exporter = OTLPMetricExporter(endpoint=endpoint, insecure=endpoint.startswith("http://"))
    provider = MeterProvider(
        resource=Resource.create({"service.name": service, "service.instance.id": instance}),
        metric_readers=[PeriodicExportingMetricReader(exporter)],
    )
    return Observability(meter_provider=provider), provider.shutdown
