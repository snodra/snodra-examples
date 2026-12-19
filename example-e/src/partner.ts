/**
 * The partner as invoicing authority (contracts/partner.md): fake-partner's `POST /jobs` and `GET /jobs/{jobId}`, the
 * invoicing saga's two commands that call them (each an idempotent handler of this service), and the partner's
 * answers: its webhook (`POST /partner/webhook`) and its reply topic, both feeding the one external source
 * `partner`, de-duplicated by the notification's `deliveryId`.
 *
 * Every job names this service's own webhook and reply topic, whatever the customer's prefix: the partner chooses
 * the target by the prefix, not the customer (contracts/partner.md, "The saga's side"), so a `webhook-`, `topic-` or
 * unprefixed customer is answered by the webhook or the topic and a `poll-` customer is polled every 2 seconds.
 *
 * The partner's errors, as the saga relay reads them (contracts/partner.md, "The saga's side"): a connection never
 * made (refused, connect timeout, unknown host), a 5xx or a 429 are retryable (the relay sends the command again
 * later); another 4xx is a permanent failure (`FAILED`); a connection that broke after the job went out leaves the
 * outcome unknown (the saga is told `UNKNOWN_OUTCOME`). A failed poll is always retryable. Each call has a connection
 * of its own, 3 seconds to connect and 5 to read.
 */

import {
  InvalidRequestError,
  retryable,
  unknownOutcome,
  type ExternalRecord,
  type TranslatedEvent,
} from 'snodra-messaging';
import { InvoiceReady, type InvoiceReadyValue } from './billing.js';

/** The external source of the partner's notifications, on the webhook and the reply topic alike. */
export const PARTNER_SOURCE = 'partner';

/** 3 seconds to connect, 5 to read (contracts/partner.md, "The saga's side"). */
export const CONNECT_TIMEOUT_MS = 3000;
export const READ_TIMEOUT_MS = 5000;

/** The status of a job the partner has answered: for the invoicing authority, the invoice is ready. */
const JOB_DONE = 'DONE';

/** The partner refused the job for good (a 4xx other than 429): a permanent failure. */
export class PartnerRefused extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'PartnerRefused';
  }
}

/** What the partner tells this service when a job is answered, on the webhook and on the topic alike. */
export interface PartnerNotification {
  readonly deliveryId: string;
  readonly jobId: string;
  readonly name: string;
}

/** The saga's event for the notification: `billing.InvoiceReady{invoiceId: jobId, customer: name}`. */
export function answered(notification: PartnerNotification): InvoiceReadyValue {
  return InvoiceReady({ invoiceId: notification.jobId, customer: notification.name });
}

/** The `code`s undici puts on a failure that never reached the partner (refused, DNS, host or network down, timeout). */
const NEVER_CONNECTED_CODES = new Set([
  'ECONNREFUSED',
  'ENOTFOUND',
  'EHOSTUNREACH',
  'ENETUNREACH',
  'ENETDOWN',
  'EADDRNOTAVAIL',
  'EAI_AGAIN',
  'ETIMEDOUT',
]);

/**
 * Whether `error` is one of the failures of a request that never reached the partner. Node's `fetch` wraps the
 * underlying error in a `TypeError`'s `cause` (an `AggregateError` when several addresses were tried), and a
 * timeout signal raises a `DOMException` named `TimeoutError`/`AbortError` without a cause.
 */
function neverConnected(error: unknown): boolean {
  const seen = new Set<unknown>();
  const visit = (value: unknown): boolean => {
    if (value === null || typeof value !== 'object' || seen.has(value)) {
      return false;
    }
    seen.add(value);
    const candidate = value as { name?: unknown; code?: unknown; cause?: unknown; errors?: unknown };
    if (candidate.name === 'TimeoutError' || candidate.name === 'AbortError') {
      return true;
    }
    if (typeof candidate.code === 'string' && NEVER_CONNECTED_CODES.has(candidate.code)) {
      return true;
    }
    if (Array.isArray(candidate.errors) && candidate.errors.some((nested) => visit(nested))) {
      return true;
    }
    return visit(candidate.cause);
  };
  return visit(error);
}

/**
 * Decodes a partner notification; one that is none throws (`ValueError`-like: the topic translator skips it at once,
 * the webhook answers 400).
 */
export function notificationOf(payload: Uint8Array): PartnerNotification {
  let body: unknown;
  try {
    body = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(payload));
  } catch (error) {
    throw new InvalidRequestError(`not a partner notification: ${error instanceof Error ? error.message : String(error)}`);
  }
  if (body === null || typeof body !== 'object' || Array.isArray(body)) {
    throw new InvalidRequestError('not a partner notification: a JSON object is wanted');
  }
  const fields = body as Record<string, unknown>;
  const text = (name: string): string => {
    const value = fields[name];
    return typeof value === 'string' && value.trim() !== '' ? value : '';
  };
  const notification: PartnerNotification = {
    deliveryId: text('deliveryId'),
    jobId: text('jobId'),
    name: text('name'),
  };
  if (notification.deliveryId === '' || notification.jobId === '' || notification.name === '') {
    throw new InvalidRequestError('the notification needs a deliveryId, a jobId and a name');
  }
  return notification;
}

/**
 * The translator of the partner topic: a record becomes the saga's `billing.InvoiceReady` event, with the
 * notification's `deliveryId` as the de-duplication key — the same the webhook uses, so one delivery applies once
 * whichever way it comes. A malformed record throws, which the source skips at once instead of retrying it forever.
 */
export function translatePartner(record: ExternalRecord): TranslatedEvent {
  const notification = notificationOf(record.payload);
  return { event: answered(notification), dedupeKey: notification.deliveryId };
}

/** The partner's view of a job (`GET /jobs/{jobId}`). */
export interface PartnerJob {
  readonly jobId: string;
  readonly name: string;
  readonly status: string;
}

/** What `Partner` calls instead of the network; tests install a stub. */
export type PartnerTransport = (url: string, init: RequestInit) => Promise<Response>;

/**
 * A client of fake-partner at `base` (`PARTNER_URL`), the invoicing authority. `replyWebhook` and `replyTopic` are
 * this service's own, sent with every job; `transport` replaces the network, for tests.
 */
export class Partner {
  private readonly base: string;
  private readonly replyWebhook: string;
  private readonly replyTopic: string;
  private readonly transport: PartnerTransport | undefined;

  constructor(base: string, replyWebhook: string, replyTopic: string, transport?: PartnerTransport) {
    this.base = base.replace(/\/+$/, '');
    this.replyWebhook = replyWebhook;
    this.replyTopic = replyTopic;
    this.transport = transport;
  }

  private async request(url: string, init: RequestInit): Promise<Response> {
    // A connection of its own per call, with the partner's connect timeout: keep-alive would let a pooled
    // connection the partner closed look like a call that broke midway (an unknown outcome). The connect signal
    // must be released once the headers arrive: a signal passed to `fetch` stays attached to the response body,
    // so leaving its timer armed would abort the body at 3 s instead of letting `read`'s 5 s budget decide. The
    // read budget starts when the response headers arrive, in `read`.
    const connect = new AbortController();
    const timer = setTimeout(() => {
      connect.abort(new DOMException(`the partner did not answer within ${CONNECT_TIMEOUT_MS} ms`, 'TimeoutError'));
    }, CONNECT_TIMEOUT_MS);
    try {
      return await (this.transport ?? fetch)(url, { ...init, signal: connect.signal }) as Response;
    } finally {
      clearTimeout(timer);
    }
  }

  /** Reads a response's body under the partner's read timeout, which starts when this is called. */
  private async read<T>(response: Response, read: () => Promise<T>): Promise<T> {
    const budget = AbortSignal.timeout(READ_TIMEOUT_MS);
    let rejectTimeout: (reason?: unknown) => void = () => {};
    const timedOut = new Promise<never>((_, reject) => {
      rejectTimeout = reject;
    });
    const onAbort = (): void => {
      void response.body?.cancel().catch(() => {});
      rejectTimeout(budget.reason);
    };
    budget.addEventListener('abort', onAbort, { once: true });
    try {
      return await Promise.race([read(), timedOut]);
    } finally {
      budget.removeEventListener('abort', onAbort);
    }
  }

  /**
   * Posts the job `{jobId, name, replyWebhook, replyTopic}` under `idempotencyKey` (the partner answers once per key,
   * however often the same job is submitted under it).
   */
  async submit(jobId: string, name: string, idempotencyKey: string): Promise<void> {
    const body = new TextEncoder().encode(
      `{"jobId": ${JSON.stringify(jobId)}, "name": ${JSON.stringify(name)}, "replyWebhook": ${JSON.stringify(this.replyWebhook)}, "replyTopic": ${JSON.stringify(this.replyTopic)}}`,
    );
    let response: Response;
    try {
      response = await this.request(`${this.base}/jobs`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'Idempotency-Key': idempotencyKey },
        body,
      });
    } catch (error) {
      if (neverConnected(error)) {
        throw retryable(new Error(`the job ${jobId} did not reach the partner: ${String(error)}`));
      }
      // The job went out and no answer came: it may or may not be answered.
      throw unknownOutcome(new Error(`the job ${jobId} went out and no answer came: ${String(error)}`));
    }
    const status = response.status;
    if (status >= 200 && status < 300) {
      return;
    }
    const text = await this.read(response, () => response.text()).catch(() => '');
    if (status === 429 || status >= 500) {
      throw retryable(new Error(`the partner answered the job ${jobId} ${status}: ${text.slice(0, 1024)}`));
    }
    throw new PartnerRefused(`the partner refused the job ${jobId}, ${status}: ${text.slice(0, 1024)}`);
  }

  /**
   * The partner's view of the job `jobId`; `undefined` when the partner does not know it (404). Every failure is
   * retryable: a poll can always be repeated.
   */
  async status(jobId: string): Promise<PartnerJob | undefined> {
    const path = encodeURIComponent(jobId);
    let response: Response;
    try {
      response = await this.request(`${this.base}/jobs/${path}`, { method: 'GET' });
    } catch (error) {
      throw retryable(new Error(`polling the job ${jobId}: ${String(error)}`));
    }
    if (response.status === 404) {
      return undefined;
    }
    if (response.status !== 200) {
      throw retryable(new Error(`polling the job ${jobId}: the partner answered ${response.status}`));
    }
    let body: unknown;
    try {
      body = await this.read(response, () => response.json());
    } catch (error) {
      throw retryable(new Error(`polling the job ${jobId}: an answer that is no job: ${String(error)}`));
    }
    const fields = body as Record<string, unknown>;
    const text = (value: unknown): string => (typeof value === 'string' ? value : '') as string;
    const job: PartnerJob = {
      jobId: text(fields.jobId),
      name: text(fields.name),
      status: text(fields.status),
    };
    if (job.jobId === '' || job.status === '') {
      throw retryable(new Error(`polling the job ${jobId}: an answer that is no job`));
    }
    return job;
  }
}

// --- The delivery of the webhook and the topic -------------------------------------------------------------

/** What hands a verified webhook body to the library's ingress (http.ts's `partnerRoutes`). */
export interface Ingress {
  acceptExternal(source: string, dedupeKey: string, event: unknown): Promise<string>;
}

/**
 * Applies one notification once, whichever way it came: the `billing.InvoiceReady` event of its `jobId` under the
 * external source `partner`, de-duplicated by its `deliveryId`. Returns `false` when the body is no notification (the
 * webhook's 400); a throw is any other failure (the webhook's 500, the partner retries).
 */
export function deliverNotification(
  app: Ingress,
  payload: Uint8Array,
): Promise<boolean> {
  let notification: PartnerNotification;
  try {
    notification = notificationOf(payload);
  } catch {
    return Promise.resolve(false);
  }
  return app.acceptExternal(PARTNER_SOURCE, notification.deliveryId, answered(notification)).then(() => true);
}

// --- The two idempotent handlers ---------------------------------------------------------------------------

/** How `registerPartner` names the two commands and their reply: their definitions. */
export interface PartnerDefinitions {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- a message definition, as `App` accepts it.
  readonly SubmitInvoice: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- a message definition, as `App` accepts it.
  readonly PollInvoice: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- a message definition, as `App` accepts it.
  readonly Empty: any;
}

/**
 * The app's `idempotentCommandHandler`, loosened to any command definition: `App`'s own signature constrains the
 * handler's payload to the request definition's shape, which only its caller knows.
 */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type IdempotentRegistrar = (...args: any[]) => void;

/** What the handlers need of the app: the two registrations and the event bus for the poll's publish. */
export type PartnerApp = Pick<import('snodra-messaging').App, 'idempotentCommandHandler' | 'events'>;

/** The saga's submit command, `billing.SubmitInvoice{jobId, customer}` (contracts/messages.md). */
export interface SubmitInvoiceValue {
  readonly jobId: string;
  readonly customer: string;
}

/** The saga's poll command, `billing.PollInvoice{jobId, attempt}` (contracts/messages.md). */
export interface PollInvoiceValue {
  readonly jobId: string;
  readonly attempt: number;
}

/** The headers of the handled command (the adapter refuses a command without the idempotency key first). */
export interface CommandHeaders {
  readonly headers: Readonly<Record<string, string>>;
}

/**
 * Registers the invoicing saga's two partner commands as idempotent handlers: the submit's external-call record is
 * kept under the command's `idempotency-key` (`<sagaId>:<seq>`, from the saga relay) and the poll's under
 * `poll:<jobId>:<attempt>`, so a command the relay sends again after a success calls the partner no more and publishes
 * nothing more.
 */
export function registerPartner(
  app: PartnerApp,
  partner: Partner,
  definitions: PartnerDefinitions,
): void {
  // `App`'s registration generic constrains the handler's payload to the request definition's shape, which only the
  // caller knows; the definitions are the command types this service owns, so the loosened call is exact.
  const unbound: (app: PartnerApp, ...args: never[]) => void = app.idempotentCommandHandler as never;
  const register = unbound.bind(app) as IdempotentRegistrar;
  register(definitions.SubmitInvoice, definitions.Empty, async (cmd: SubmitInvoiceValue, context: CommandHeaders) => {
    // The adapter refused a command without the header before this body runs.
    const key = context.headers['idempotency-key'] ?? '';
    await partner.submit(cmd.jobId, cmd.customer, key);
    return {};
  });
  register(
    definitions.PollInvoice,
    definitions.Empty,
    async (cmd: PollInvoiceValue) => {
      const job = await partner.status(cmd.jobId);
      if (job === undefined || job.status !== JOB_DONE) {
        return {};
      }
      const ready = InvoiceReady({ invoiceId: cmd.jobId, customer: job.name });
      try {
        // The only publisher of `billing.InvoiceReady`, keyed by `invoiceId`: a poll can always be repeated, so a
        // publish that fails is retryable and the relay sends the poll again, rather than failing the saga.
        await app.events.publish(ready, { key: ready.invoiceId });
      } catch (error) {
        throw retryable(new Error(`the invoice ${cmd.jobId} is ready but could not be published: ${String(error)}`));
      }
      return {};
    },
    { key: (cmd: PollInvoiceValue) => `poll:${cmd.jobId}:${cmd.attempt}` },
  );
}

// --- The reply topic ----------------------------------------------------------------------------------------

/** What `registerPartnerTopic` needs of the app and the Kafka add-on. */
export interface TopicApp {
  externalSource(name: string, provider: unknown, translator: unknown): void;
}

/** A partner topic source provider, as the Kafka add-on's `kafkaExternalSource` builds one. */
export type TopicProvider = { readonly name?: string; readonly source: string; readonly subscription: string };

/**
 * Registers the partner's reply topic as the external source `partner` on `app`: one source for the topic and the
 * webhook alike, so one delivery applies once over both.
 */
export function registerPartnerTopic(app: TopicApp, provider: TopicProvider): void {
  app.externalSource(PARTNER_SOURCE, provider, translatePartner);
}
