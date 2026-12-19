/**
 * Metrics over OTLP/gRPC: the library's observability package (`snodra-messaging-observability`) records on the meter
 * provider this file builds with the OpenTelemetry SDK when `SNODRA_OTLP_ENDPOINT` is set. The export interval is
 * `OTEL_METRIC_EXPORT_INTERVAL` (60 s by default; 5 s in the sandbox, so Grafana sees traffic within seconds), read
 * here: the JavaScript SDK's reader does not read it itself.
 *
 * The context manager is installed first, before the app is built (the package's README): the API's own is a no-op,
 * and without one a handler's span is not current across its `await`s.
 */

import { context } from '@opentelemetry/api';
import { AsyncLocalStorageContextManager } from '@opentelemetry/context-async-hooks';
import { OTLPMetricExporter } from '@opentelemetry/exporter-metrics-otlp-grpc';
import { resourceFromAttributes } from '@opentelemetry/resources';
import { MeterProvider, PeriodicExportingMetricReader } from '@opentelemetry/sdk-metrics';
import type { Telemetry } from 'snodra-messaging';
import { observability } from 'snodra-messaging-observability';

/** The default export interval, in milliseconds. */
const EXPORT_INTERVAL_MS = 60_000;

function exportInterval(env: Readonly<Record<string, string | undefined>>): number {
  const text = (env.OTEL_METRIC_EXPORT_INTERVAL ?? '').trim();
  const value = /^[0-9]+$/.test(text) ? Number(text) : 0;
  return value > 0 ? value : EXPORT_INTERVAL_MS;
}

/**
 * The library's telemetry on an OTLP meter provider for `endpoint`, and the provider's shutdown. With no endpoint there
 * are no metrics: `undefined` and a shutdown that does nothing.
 */
export function initMetrics(
  service: string,
  instance: string,
  endpoint: string | undefined,
  env: Readonly<Record<string, string | undefined>> = process.env,
): { telemetry: Telemetry | undefined; shutdown: () => Promise<void> } {
  if (endpoint === undefined) {
    return { telemetry: undefined, shutdown: async () => undefined };
  }
  context.setGlobalContextManager(new AsyncLocalStorageContextManager().enable());
  const interval = exportInterval(env);
  const provider = new MeterProvider({
    resource: resourceFromAttributes({ 'service.name': service, 'service.instance.id': instance }),
    readers: [
      new PeriodicExportingMetricReader({
        exporter: new OTLPMetricExporter({ url: endpoint }),
        exportIntervalMillis: interval,
        exportTimeoutMillis: Math.min(interval, 30_000),
      }),
    ],
  });
  return { telemetry: observability({ meterProvider: provider }), shutdown: () => provider.shutdown() };
}
