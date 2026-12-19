/**
 * example-e built: the app with every handler registered, its HTTP routes and its schedule, on the stores it is given.
 * `main.ts` runs it on MySQL and Kafka; the tests build it on the library's in-memory stores, never started.
 */

import { readFileSync } from 'node:fs';
import { App, type AppOptions, type AppSettingsInput } from 'snodra-messaging';
import { Audit, auditRoutes, registerAudit } from './audit.js';
import { NoContent, PollInvoice, SubmitInvoice } from './billing.js';
import { DeadLetterControl, deadLetterRoutes } from './deadletters.js';
import { EventsSeen, eventRoutes, registerEvents } from './events.js';
import { factsRoutes, registerFacts } from './facts.js';
import { partnerRoutes, type Route, route } from './http.js';
import { invoiceReactions, Invoices, invoiceRoutes, registerInvoices, registerInvoiceFailed } from './invoices.js';
import { invoicingSaga } from './invoicing-saga.js';
import { Palindromes, registerPalindromes } from './palindrome.js';
import { deliverNotification, Partner, registerPartner, registerPartnerTopic } from './partner.js';
import { RingCaller, ringRoutes } from './ring.js';
import { Schedule, scheduleRoutes } from './schedule.js';
import type { Settings } from './settings.js';
import { registerShared, Shared, sharedRoutes } from './shared.js';

/** The library's npm package, its published name. */
export const LIBRARY = 'snodra-messaging';

/** The installed library's version, from its package manifest. */
export function libraryVersion(): string {
  const manifest = new URL('../package.json', import.meta.resolve(LIBRARY));
  return (JSON.parse(readFileSync(manifest, 'utf8')) as { version: string }).version;
}

/** What `build()` returns. */
export interface Service {
  readonly app: App;
  readonly shared: Shared;
  readonly seen: EventsSeen;
  readonly audit: Audit;
  readonly invoices: Invoices;
  readonly schedule: Schedule;
  readonly routes: readonly Route[];
}

/** A partner topic source provider, as the Kafka add-on's `kafkaExternalSource` builds one. */
export type PartnerTopicProvider = {
  readonly name?: string;
  readonly source: string;
  readonly subscription: string;
  subscribe(): Promise<unknown>;
  close?(): Promise<void>;
};

/**
 * `GET /info`: `rejection` is the message of the newest refusal of this instance's `Register` by any hub since it
 * started (the library keeps it after a hub accepts again), or `null`; `throughHub` is the library's
 * `alwaysRouteThroughHub` (`SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB`).
 */
export function info(settings: Settings, app: App, throughHub: boolean, version: string): Record<string, unknown> {
  const rejection = app.rejection();
  return {
    service: settings.service,
    language: 'typescript',
    library: LIBRARY,
    libraryVersion: version,
    instance: settings.instance,
    neighbour: settings.neighbour,
    rejection: rejection === undefined ? null : rejection.message || rejection.code,
    throughHub,
  };
}

/** The app of `settings` on `options`' stores, every handler registered, its routes and its schedule. */
export function build(
  settings: Settings,
  library: AppSettingsInput,
  options: AppOptions,
  partnerTopic?: PartnerTopicProvider,
): Service {
  const app = new App(library, options);
  const shared = new Shared(settings.service, settings.instance);
  const seen = new EventsSeen();
  const audit = new Audit();
  const invoices = new Invoices(app);
  registerPalindromes(app, new Palindromes(app));
  registerShared(app, shared);
  registerInvoices(app, invoices);
  registerInvoiceFailed(app);
  registerFacts(app, settings.service, settings.instance, invoices);
  const partner = new Partner(settings.partnerUrl, settings.replyWebhook, settings.partnerTopic);
  registerPartner(app, partner, { SubmitInvoice, PollInvoice, Empty: NoContent });
  if (partnerTopic !== undefined) {
    // The reply topic, read as the external source `partner` over the Kafka add-on: one source for the topic and
    // the webhook alike. Nothing subscribes before `app.start()`, so an in-memory build without a topic runs.
    registerPartnerTopic(app, partnerTopic);
  }
  app.saga(invoicingSaga(invoices));
  registerEvents(app, seen, invoiceReactions(invoices));
  registerAudit(app, audit);
  const ring = new RingCaller(app, settings.service, settings.neighbour);
  const schedule = new Schedule(settings.schedule, app, ring, shared);
  const version = libraryVersion();
  const throughHub = library.alwaysRouteThroughHub === true;

  const routes: Route[] = [
    route('GET', '/info', () => info(settings, app, throughHub, version)),
    ...scheduleRoutes(schedule),
    ...ringRoutes(ring),
    ...eventRoutes(seen),
    ...sharedRoutes(app, shared),
    ...invoiceRoutes(app),
    ...partnerRoutes(settings.partnerWebhookSecret, (body) => deliverNotification(app, body)),
    ...factsRoutes(app),
    ...auditRoutes(app, audit),
    ...deadLetterRoutes(new DeadLetterControl(app.deadLetters)),
  ];
  return { app, shared, seen, audit, invoices, schedule, routes };
}
