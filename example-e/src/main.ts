/**
 * example-e, the TypeScript example service of the Snodra examples, on the npm package `snodra-messaging`: the
 * palindrome toy (`palindrome.ts`), the invoices of the order story (`billing.ts`, `invoices.ts`), its share of the
 * shared queries (`shared.ts`, `facts.ts`), the events it sees (`events.ts`) and the audit (`audit.ts`,
 * `deadletters.ts`), with the HTTP API every example service serves (`http.ts`, `ring.ts`) and the built-in schedule
 * that calls it (`schedule.ts`). Kafka is its event store; MySQL,
 * through the SQL add-on, its message store (the outbox, the processed events, the dead letters, the processor
 * control, the sagas, their deadlines and the external calls).
 *
 * Run it with `node dist/main.js`.
 */

import { once } from 'node:events';
import { settingsFromEnv } from 'snodra-messaging';
import { kafka, kafkaConfigFromEnv, kafkaExternalSource } from 'snodra-messaging-kafka';
import { sql, sqlConfigFromEnv } from 'snodra-messaging-sql';
import { buildServer } from './http.js';
import { untilAborted } from './schedule.js';
import { build } from './service.js';
import { type Settings, settingsFromEnvironment } from './settings.js';
import { initMetrics } from './telemetry.js';

/** How long the app has to shut down once the HTTP server stopped. */
const SHUTDOWN_GRACE_MS = 20_000;

async function main(settings: Settings): Promise<void> {
  const metrics = initMetrics(settings.service, settings.instance, settings.otlpEndpoint);
  try {
    await run(settings, metrics.telemetry);
  } finally {
    // Also when the service could not be built or started: the meter provider's exporter ends with it.
    await metrics.shutdown().catch(() => undefined);
  }
}

async function run(settings: Settings, telemetry: Parameters<typeof build>[2]['telemetry']): Promise<void> {
  const library = settingsFromEnv({ ...process.env, SNODRA_SERVICE_NAME: settings.service });
  const service = build(
    settings,
    library,
    {
      // The message store: the service's own MySQL database; start applies the frozen schema.
      store: sql(sqlConfigFromEnv()),
      // The event store: Kafka.
      eventStore: kafka(kafkaConfigFromEnv()),
      ...(telemetry === undefined ? {} : { telemetry }),
    },
    // The partner's reply topic, read as the external source `partner`.
    kafkaExternalSource('partner', settings.service, { topic: settings.partnerTopic }),
  );
  const { app } = service;
  const server = buildServer(service.routes, app);

  // The handlers are installed before the start, so a signal that arrives while the service is starting still stops it.
  const stop = new AbortController();
  const onSignal = () => stop.abort();
  process.once('SIGTERM', onSignal);
  process.once('SIGINT', onSignal);
  let started = false;
  const tasks: Promise<unknown>[] = [];
  try {
    await app.start();
    started = true;
    server.listen(settings.port);
    await once(server, 'listening');
    console.log(`HTTP on port ${settings.port}, neighbour ${settings.neighbour}`);
    // Both tasks end at the abort: `ready()` settles only on its own, so it is raced against the signal.
    tasks.push(
      untilAborted(app.ready(30_000), stop.signal).then(
        (ready) => {
          if (ready === false) {
            console.warn('no hub confirmed the registration within 30 s; still trying in the background');
          }
        },
        (error: unknown) => console.warn('a hub refused the registration; still trying:', error),
      ),
      service.schedule.start(stop.signal).catch((error: unknown) => console.error('the schedule stopped:', error)),
    );
    if (!stop.signal.aborted) {
      await once(stop.signal, 'abort');
    }
  } finally {
    process.off('SIGTERM', onSignal);
    process.off('SIGINT', onSignal);
    stop.abort();
    console.log('shutting down');
    await new Promise<void>((resolve) => server.close(() => resolve()));
    // The schedule ends at the abort (the round in flight is dropped) before the hub connections close.
    await Promise.allSettled(tasks);
    if (started) {
      const timer = setTimeout(() => {
        console.error(`the app did not shut down within ${SHUTDOWN_GRACE_MS / 1000} s`);
        process.exit(1);
      }, SHUTDOWN_GRACE_MS);
      timer.unref();
      await app.shutdown();
    }
  }
}

// The settings first: a wrong value stops the service with one line, `<VARIABLE>: <what is wrong>`.
let settings: Settings;
try {
  settings = settingsFromEnvironment();
} catch (error) {
  console.error(error instanceof Error ? error.message : String(error));
  process.exit(2);
}
main(settings).catch((error: unknown) => {
  console.error('example-e:', error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
});
