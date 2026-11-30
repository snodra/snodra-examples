package main

// Metrics over OTLP/gRPC: the library's observability module records on the global meter provider, which this file
// installs with the OpenTelemetry SDK when SNODRA_OTLP_ENDPOINT is set. The export interval is the SDK's
// OTEL_METRIC_EXPORT_INTERVAL (60 s by default; 5 s in the sandbox, so Grafana sees traffic within seconds).

import (
	"context"

	snodra "github.com/snodra/snodra-messaging-go"
	"github.com/snodra/snodra-messaging-go/observability"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetricgrpc"
	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
	"go.opentelemetry.io/otel/sdk/resource"
)

// initMetrics installs the OTLP meter provider for endpoint and returns the library's instrumentation and the
// provider's shutdown. With no endpoint there are no metrics: a nil instrumentation and a shutdown that does nothing.
func initMetrics(ctx context.Context, service, instance, endpoint string) (snodra.Instrumentation,
	func(context.Context) error, error) {
	if endpoint == "" {
		return nil, func(context.Context) error { return nil }, nil
	}
	exporter, err := otlpmetricgrpc.New(ctx, otlpmetricgrpc.WithEndpointURL(endpoint))
	if err != nil {
		return nil, nil, err
	}
	res := resource.NewSchemaless(
		attribute.String("service.name", service),
		attribute.String("service.instance.id", instance),
	)
	provider := sdkmetric.NewMeterProvider(
		sdkmetric.WithResource(res),
		sdkmetric.WithReader(sdkmetric.NewPeriodicReader(exporter)),
	)
	otel.SetMeterProvider(provider)
	return observability.New(), provider.Shutdown, nil
}
