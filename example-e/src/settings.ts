/**
 * The service's own settings, from the environment. The library reads its `SNODRA_*` variables itself
 * (`settingsFromEnv`), the Kafka add-on `SNODRA_KAFKA_BOOTSTRAP_SERVERS` (`kafkaConfigFromEnv`) and the SQL add-on
 * `SNODRA_STORE_SQL_URL` and `SNODRA_STORE_SQL_DIALECT` (`sqlConfigFromEnv`).
 *
 * | Variable | Default | Meaning |
 * |---|---|---|
 * | SNODRA_SERVICE_NAME | example-e | the service's name (the library reads it too) |
 * | SERVER_PORT | 8096 | the HTTP port (8080 in the image) |
 * | HOSTNAME | local | this instance's host name, the `instance` it writes |
 * | EXAMPLES_NEIGHBOUR | example-a | the next service in the ring, one of the other four |
 * | PARTNER_URL | http://localhost:8095 | where fake-partner, the invoicing authority, is (a trailing `/` is dropped) |
 * | PARTNER_WEBHOOK_SECRET | dev-only-partner-webhook-secret | the shared webhook secret: a dev-only value, not a secret |
 * | PARTNER_REPLY_WEBHOOK | http://localhost:<SERVER_PORT>/partner/webhook | the service's own webhook, with every job |
 * | PARTNER_TOPIC | partner.example-e.events | this service's reply topic, sent with every job |
 * | SNODRA_OTLP_ENDPOINT | none | the OTLP/gRPC endpoint of the metrics; none: no metrics |
 * | OTEL_METRIC_EXPORT_INTERVAL | 60000 | how often the metrics are exported, in milliseconds |
 *
 * The built-in schedule's three variables (contracts/http.md, "GET /schedule"):
 *
 * | Variable | Default | Meaning |
 * |---|---|---|
 * | EXAMPLES_SCHEDULE | on | `on` or `off` |
 * | EXAMPLES_SCHEDULE_MIN | 30s | the shortest wait before a round: a whole number followed by `ms`, `s` or `m` |
 * | EXAMPLES_SCHEDULE_MAX | 60s | the longest, not below the shortest |
 */

/** The services example-e may send its ring calls to: every other one. */
export const NEIGHBOURS = ['example-a', 'example-b', 'example-c', 'example-d'] as const;

/** The schedule's settings; `minMs` and `maxMs` the bounds, `minText` and `maxText` as given, which `GET /schedule` shows. */
export interface ScheduleSettings {
  readonly enabled: boolean;
  readonly minMs: number;
  readonly maxMs: number;
  readonly minText: string;
  readonly maxText: string;
}

export interface Settings {
  readonly service: string;
  readonly instance: string;
  readonly port: number;
  readonly neighbour: string;
  readonly otlpEndpoint: string | undefined;
  readonly partnerUrl: string;
  readonly partnerWebhookSecret: string;
  readonly replyWebhook: string;
  readonly partnerTopic: string;
  readonly schedule: ScheduleSettings;
}

type Environment = Readonly<Record<string, string | undefined>>;

/** `name` from `env`, trimmed; a blank variable counts as unset. */
function value(env: Environment, name: string, fallback: string): string {
  return (env[name] ?? '').trim() || fallback;
}

const DURATION = /^([0-9]+)(ms|s|m)$/;
const UNIT_MS: Readonly<Record<string, number>> = { ms: 1, s: 1000, m: 60_000 };

/** `text` in milliseconds: a whole number followed by `ms`, `s` or `m`. */
function duration(name: string, text: string): number {
  const match = DURATION.exec(text);
  if (match === null) {
    throw new Error(`${name}: ${JSON.stringify(text)} is not a duration (a whole number followed by ms, s or m)`);
  }
  return Number(match[1]) * (UNIT_MS[match[2] as string] as number);
}

/** The schedule's settings; a wrong value is an `Error` whose text is `<VARIABLE>: <what is wrong>`. */
export function scheduleSettingsFromEnvironment(env: Environment = process.env): ScheduleSettings {
  const switched = value(env, 'EXAMPLES_SCHEDULE', 'on');
  if (switched !== 'on' && switched !== 'off') {
    throw new Error(`EXAMPLES_SCHEDULE: ${JSON.stringify(switched)} is neither on nor off`);
  }
  const minText = value(env, 'EXAMPLES_SCHEDULE_MIN', '30s');
  const maxText = value(env, 'EXAMPLES_SCHEDULE_MAX', '60s');
  const minMs = duration('EXAMPLES_SCHEDULE_MIN', minText);
  const maxMs = duration('EXAMPLES_SCHEDULE_MAX', maxText);
  if (minMs > maxMs) {
    throw new Error(`EXAMPLES_SCHEDULE_MIN: ${minText} is greater than EXAMPLES_SCHEDULE_MAX (${maxText})`);
  }
  return { enabled: switched === 'on', minMs, maxMs, minText, maxText };
}

function trimSlash(text: string): string {
  return text.replace(/\/+$/, '');
}

/**
 * The settings from `env`; a blank variable counts as unset. A port that is not one, a neighbour outside the ring or
 * a wrong schedule setting is an `Error` naming the variable.
 */
export function settingsFromEnvironment(env: Environment = process.env): Settings {
  const portText = value(env, 'SERVER_PORT', '8096');
  const port = /^[0-9]+$/.test(portText) ? Number(portText) : 0;
  if (!(port >= 1 && port <= 65535)) {
    throw new Error(`SERVER_PORT: ${JSON.stringify(env.SERVER_PORT)} is not a port`);
  }
  const neighbour = value(env, 'EXAMPLES_NEIGHBOUR', 'example-a');
  if (!(NEIGHBOURS as readonly string[]).includes(neighbour)) {
    throw new Error(
      `EXAMPLES_NEIGHBOUR: ${JSON.stringify(neighbour)} is not one of ${NEIGHBOURS.join(', ')} (example-e is not its own neighbour)`,
    );
  }
  const otlp = value(env, 'SNODRA_OTLP_ENDPOINT', '');
  return {
    service: value(env, 'SNODRA_SERVICE_NAME', 'example-e'),
    instance: value(env, 'HOSTNAME', 'local'),
    port,
    neighbour,
    otlpEndpoint: otlp === '' ? undefined : otlp,
    partnerUrl: trimSlash(value(env, 'PARTNER_URL', 'http://localhost:8095')),
    partnerWebhookSecret: value(env, 'PARTNER_WEBHOOK_SECRET', 'dev-only-partner-webhook-secret'),
    replyWebhook: trimSlash(value(env, 'PARTNER_REPLY_WEBHOOK', `http://localhost:${port}/partner/webhook`)),
    partnerTopic: value(env, 'PARTNER_TOPIC', 'partner.example-e.events'),
    schedule: scheduleSettingsFromEnvironment(env),
  };
}
