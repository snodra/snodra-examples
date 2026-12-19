/**
 * The invoices example-e owns in the order story (contracts/messages.md, "Billing (example-e)"; contracts/http.md, "The
 * story"): this instance's invoices, in memory, the handlers of the three commands and the three queries, their HTTP
 * endpoints, and the default processor's reactions to the story.
 *
 * A command changes the state and then publishes its event (the outbox is a database write); when the publish fails,
 * the change is taken back (the fact always, the status only while it is still the one the command set), so the
 * command fails as a whole and a repeat publishes again. It fails with the library's retryable marker (`retryable`): a
 * saga's relay sends it again; an HTTP caller gets the handler error. Every status change is emitted to the
 * `WatchInvoice` subscriptions, creation included. The state is read and written without awaiting in between, so the
 * single-threaded event loop needs no lock; `resolve` awaits its two lookups before it looks at the state again.
 */

import {
  type App,
  type HandlerContext,
  InvalidRequestError,
  type MessageDefinition,
  type PublishOptions,
  retryable,
  type SendOptions,
  type t,
} from 'snodra-messaging';
import {
  CREDITED,
  CreditInvoice,
  CreditNoteIssued,
  FAILED,
  GetInvoice,
  GetOrder,
  GetPayment,
  Invoice,
  InvoiceFailed,
  InvoiceIssued,
  InvoiceRequested,
  InvoiceStatus,
  type InvoiceStatusValue,
  type InvoiceValue,
  InvoiceVoided,
  ISSUED,
  IssueInvoice,
  type IssueInvoiceValue,
  ListInvoices,
  Order,
  PENDING,
  Payment,
  UNKNOWN,
  VOIDED,
  VoidInvoice,
  WatchInvoice,
} from './billing.js';
import type { Reaction } from './events.js';
import { ApiError, BodyFields, json, pathId, queryParams, type Route, route } from './http.js';
import { now, type OrderCancelled, type PaymentCaptured, type PaymentRefunded } from './messages.js';
import { collectList, watch, watchParams } from './shared.js';

/** An invoice's id is made from its order's: `inv-<orderId>`; its payment's `pay-<orderId>`. */
export const INVOICE_PREFIX = 'inv-';
export const PAYMENT_PREFIX = 'pay-';
/** A customer billing never issues an invoice for: the invoice stays `PENDING`. */
export const NO_INVOICE_PREFIX = 'noinvoice-';
/** The reason of a void or a credit over HTTP. */
export const REQUESTED = 'REQUESTED';
export const ORDER_CANCELLED = 'ORDER_CANCELLED';
export const PAYMENT_REFUNDED = 'PAYMENT_REFUNDED';

const ISSUED_EVENT = InvoiceIssued.type;
const VOIDED_EVENT = InvoiceVoided.type;
const CREDITED_EVENT = CreditNoteIssued.type;

/**
 * A saga's outcome met a status that another outcome of the same saga set and has not committed yet (the authority's
 * answer and the timeout, for example): the saga's handling fails. The library attempts an event's handling twice in
 * quick succession (a deadline's is left for its next claim); by then the other handling has usually committed and the
 * saga is found as it left it (ended). An event's handling that loses both attempts is parked as a saga failure, and
 * nothing is published for it.
 */
export class OutcomeRace extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'OutcomeRace';
  }
}

/** What hands an invoice's change to the subscriptions this instance serves: the library's `Updates`. */
export interface Emitter {
  emit(match: ((query: { invoiceId: string }) => boolean) | undefined, update: InvoiceValue): number;
}

/** What the invoices send and publish through: the app's query bus and event bus. */
export interface Buses {
  readonly queries: {
    send(request: unknown, reply: MessageDefinition<t.AnyJsonShape>, options?: SendOptions): Promise<t.JsonValue>;
  };
  readonly events: { publish(value: unknown, options?: PublishOptions): Promise<void> };
}

/** A shared billing event this instance published for an order, with the invoice it is about. */
interface Fact {
  readonly invoiceId: string;
  readonly type: string;
  readonly at: string;
}

/** An invoice this instance does not know: the asked id, `UNKNOWN`, every other field empty. */
export function unknownInvoice(invoiceId: string): InvoiceValue {
  return {
    invoiceId,
    orderId: '',
    paymentId: '',
    customer: '',
    sku: '',
    amount: 0,
    status: UNKNOWN,
    number: '',
    reason: '',
    creditNoteId: '',
    at: '',
  };
}

function blank(value: string): boolean {
  return value.trim() === '';
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

/** A lookup's answer: the reply's fields when the owner knows the resource, `undefined` when it does not. */
type Looked = { readonly known: Record<string, unknown> | undefined; readonly error: unknown };

/** This instance's invoices, in memory, and the shared billing events it published for each order. */
export class Invoices {
  private readonly invoices = new Map<string, InvoiceValue>(); // in the order they were recorded
  private readonly history = new Map<string, Fact[]>(); // by orderId, oldest first
  /** Reaches the open `WatchInvoice` subscriptions (set by `registerInvoices`). */
  updates: Emitter | undefined;

  constructor(private readonly buses: Buses) {}

  private emit(invoice: InvoiceValue): void {
    const snapshot = { ...invoice };
    this.updates?.emit((query) => query.invoiceId === snapshot.invoiceId, snapshot);
  }

  private record(invoice: InvoiceValue, type: string, at: string): void {
    const facts = this.history.get(invoice.orderId) ?? [];
    facts.push({ invoiceId: invoice.invoiceId, type, at });
    this.history.set(invoice.orderId, facts);
  }

  private drop(invoiceId: string, orderId: string, type: string, at: string): void {
    const facts = (this.history.get(orderId) ?? []).filter(
      (fact) => !(fact.invoiceId === invoiceId && fact.type === type && fact.at === at),
    );
    if (facts.length === 0) {
      this.history.delete(orderId);
    } else {
      this.history.set(orderId, facts);
    }
  }

  /** `event` published keyed by `orderId`; when that fails, `undo` runs and the failure is retryable. */
  private async publish(event: unknown, type: string, invoiceId: string, orderId: string, undo: () => void) {
    try {
      await this.buses.events.publish(event, { key: orderId });
    } catch (error) {
      undo();
      const detail = error instanceof Error ? error.message : String(error);
      throw retryable(new Error(`${type} of ${invoiceId} could not be published: ${detail}`, { cause: error }));
    }
  }

  /** Sends one lookup to its owner; a failed one is remembered, so a missing fallback can fail with it. */
  private async lookup(
    request: unknown,
    reply: MessageDefinition<t.AnyJsonShape>,
    orderId: string,
  ): Promise<Looked> {
    try {
      const answer = await this.buses.queries.send(request, reply, { routingKey: orderId });
      if (answer !== null && typeof answer === 'object' && (answer as { status?: unknown }).status !== UNKNOWN) {
        return { known: answer as Record<string, unknown>, error: undefined };
      }
      return { known: undefined, error: undefined };
    } catch (error) {
      return { known: undefined, error };
    }
  }

  /**
   * `billing.IssueInvoice`: an invoice already known replies its status, changes nothing and publishes nothing.
   * Otherwise the order's owner and the payment's owner are asked first (`orders.GetOrder`, `payments.GetPayment`): a
   * known order gives `customer` and `sku`, a known payment `amount`; for an owner that answers `UNKNOWN` (or cannot be
   * reached) the command's own values are used, and a missing one is `INVALID_REQUEST` (the lookup's own failure when
   * it failed). The invoice is recorded `PENDING`, then `billing.InvoiceRequested` is published keyed by `orderId`,
   * unless the customer starts with `noinvoice-`.
   */
  async resolve(command: IssueInvoiceValue): Promise<InvoiceStatusValue> {
    if (blank(command.invoiceId) || blank(command.orderId) || blank(command.paymentId)) {
      throw new InvalidRequestError('invoiceId, orderId and paymentId must not be blank');
    }
    const known = this.invoices.get(command.invoiceId);
    if (known !== undefined) {
      return InvoiceStatus({ invoiceId: known.invoiceId, status: known.status });
    }
    const [order, payment] = await Promise.all([
      this.lookup(GetOrder({ orderId: command.orderId }), Order, command.orderId),
      this.lookup(GetPayment({ paymentId: command.paymentId }), Payment, command.orderId),
    ]);
    const customer = order.known !== undefined ? text(order.known.customer) : command.customer;
    const sku = order.known !== undefined ? text(order.known.sku) : command.sku;
    const paid = payment.known?.amount;
    const amount = payment.known !== undefined && Number.isSafeInteger(paid) ? (paid as number) : command.amount;
    if (blank(customer) || blank(sku)) {
      throw order.error ?? new InvalidRequestError(`no customer and sku for invoice ${command.invoiceId}`);
    }
    if (amount < 1) {
      throw payment.error ?? new InvalidRequestError(`no amount for invoice ${command.invoiceId}`);
    }

    // The lookups were awaited: the same invoice may have been recorded meanwhile.
    const meanwhile = this.invoices.get(command.invoiceId);
    if (meanwhile !== undefined) {
      return InvoiceStatus({ invoiceId: meanwhile.invoiceId, status: meanwhile.status });
    }
    const at = now();
    const invoice: InvoiceValue = {
      invoiceId: command.invoiceId,
      orderId: command.orderId,
      paymentId: command.paymentId,
      customer,
      sku,
      amount,
      status: PENDING,
      number: '',
      reason: '',
      creditNoteId: '',
      at,
    };
    this.invoices.set(invoice.invoiceId, invoice);
    this.emit(invoice);
    if (!customer.startsWith(NO_INVOICE_PREFIX)) {
      const event = InvoiceRequested({ invoiceId: invoice.invoiceId, orderId: invoice.orderId, customer, sku, amount, at });
      await this.publish(event, InvoiceRequested.type, invoice.invoiceId, invoice.orderId, () => {
        const current = this.invoices.get(invoice.invoiceId);
        if (current !== undefined && current.status === PENDING && current.at === at) {
          this.invoices.delete(invoice.invoiceId);
          this.emit(unknownInvoice(invoice.invoiceId));
        }
      });
    }
    return InvoiceStatus({ invoiceId: invoice.invoiceId, status: PENDING });
  }

  /**
   * `billing.VoidInvoice`: a `PENDING` or `ISSUED` invoice becomes `VOIDED` with `reason` and `billing.InvoiceVoided`
   * is published; a final one is unchanged (nothing published), an unknown one `UNKNOWN`.
   */
  async void_(invoiceId: string, reason: string): Promise<InvoiceStatusValue> {
    const invoice = this.invoices.get(invoiceId);
    if (invoice === undefined) {
      return InvoiceStatus({ invoiceId, status: UNKNOWN });
    }
    if (invoice.status !== PENDING && invoice.status !== ISSUED) {
      return InvoiceStatus({ invoiceId, status: invoice.status });
    }
    const before = { ...invoice };
    const at = now();
    Object.assign(invoice, { status: VOIDED, reason, at });
    this.record(invoice, VOIDED_EVENT, at);
    this.emit(invoice);
    const event = InvoiceVoided({ invoiceId, orderId: invoice.orderId, reason, at });
    await this.publish(event, VOIDED_EVENT, invoiceId, invoice.orderId, () => this.undo(before, VOIDED_EVENT, at));
    return InvoiceStatus({ invoiceId, status: VOIDED });
  }

  /**
   * `billing.CreditInvoice`: an `ISSUED` invoice becomes `CREDITED` with `creditNoteId` `cn-<orderId>` and `reason`,
   * and `billing.CreditNoteIssued` is published; any other is unchanged (nothing published), an unknown one `UNKNOWN`.
   */
  async credit(invoiceId: string, reason: string): Promise<InvoiceStatusValue> {
    const invoice = this.invoices.get(invoiceId);
    if (invoice === undefined) {
      return InvoiceStatus({ invoiceId, status: UNKNOWN });
    }
    if (invoice.status !== ISSUED) {
      return InvoiceStatus({ invoiceId, status: invoice.status });
    }
    const before = { ...invoice };
    const at = now();
    const creditNoteId = `cn-${invoice.orderId}`;
    Object.assign(invoice, { status: CREDITED, reason, creditNoteId, at });
    this.record(invoice, CREDITED_EVENT, at);
    this.emit(invoice);
    const event = CreditNoteIssued({
      creditNoteId,
      invoiceId,
      orderId: invoice.orderId,
      amount: invoice.amount,
      reason,
      at,
    });
    await this.publish(event, CREDITED_EVENT, invoiceId, invoice.orderId, () => this.undo(before, CREDITED_EVENT, at));
    return InvoiceStatus({ invoiceId, status: CREDITED });
  }

  /**
   * Takes back the void or the credit whose event (`type`, `at`) could not be published: its fact goes, and the invoice
   * is again as it was (`before`) while it still has what the command set.
   */
  private undo(before: InvoiceValue, type: string, at: string): void {
    this.drop(before.invoiceId, before.orderId, type, at);
    const invoice = this.invoices.get(before.invoiceId);
    const setTo = type === VOIDED_EVENT ? VOIDED : CREDITED;
    if (invoice === undefined || invoice.status !== setTo || invoice.at !== at) {
      return;
    }
    Object.assign(invoice, before);
    this.emit(invoice);
  }

  /**
   * Sets the invoicing saga's outcome before the saga records its event (contracts/messages.md, "The story's sagas"):
   * `ISSUED` with `number` `INV-<orderId>` (its `billing.InvoiceIssued` becomes a fact of the order), or `FAILED` with
   * `reason`. Returns the `at` it was set with: the event's.
   *
   * `undefined`, and nothing changes, when the event must not be published: the invoice is unknown on this instance
   * (lost on restart), or it is final from outside the saga (`VOIDED`, `CREDITED`). The same outcome set again (the
   * saga's handler attempted again after its transaction rolled back) returns the `at` it was set with. Any other status
   * than `PENDING` was set by another outcome of the same saga that has not committed yet: `OutcomeRace`.
   */
  settle(invoiceId: string, status: string, reason = ''): string | undefined {
    if (status !== ISSUED && status !== FAILED) {
      throw new Error(`${status} is no outcome of the invoicing saga`);
    }
    const invoice = this.invoices.get(invoiceId);
    if (invoice === undefined) {
      return undefined;
    }
    if (invoice.status === status && invoice.reason === reason) {
      return invoice.at;
    }
    if (invoice.status === VOIDED || invoice.status === CREDITED) {
      return undefined;
    }
    if (invoice.status !== PENDING) {
      throw new OutcomeRace(
        `invoice ${invoiceId} is ${invoice.status} ${invoice.reason}, set by another outcome of its saga`,
      );
    }
    const at = now();
    if (status === ISSUED) {
      Object.assign(invoice, { status, number: `INV-${invoice.orderId}`, at });
      this.record(invoice, ISSUED_EVENT, at);
    } else {
      Object.assign(invoice, { status, reason, at });
    }
    this.emit(invoice);
    return at;
  }

  /** The invoice, written with the status `UNKNOWN` when this instance does not know it. */
  get(invoiceId: string): InvoiceValue {
    const invoice = this.invoices.get(invoiceId);
    return invoice === undefined ? unknownInvoice(invoiceId) : { ...invoice };
  }

  /** The invoice of the order: `inv-<orderId>`, or the last invoice recorded with `orderId`. */
  invoiceOf(orderId: string): InvoiceValue | undefined {
    const own = this.invoices.get(INVOICE_PREFIX + orderId);
    if (own !== undefined) {
      return { ...own };
    }
    let last: InvoiceValue | undefined;
    for (const invoice of this.invoices.values()) {
      if (invoice.orderId === orderId) {
        last = invoice;
      }
    }
    return last === undefined ? undefined : { ...last };
  }

  /**
   * What this instance knows of the order: the status of its invoice (`UNKNOWN` when none) and the shared billing
   * events it published for it, oldest first.
   */
  facts(orderId: string): { status: string; facts: { type: string; at: string }[] } {
    const invoice = this.invoiceOf(orderId);
    return {
      status: invoice?.status ?? UNKNOWN,
      facts: (this.history.get(orderId) ?? []).map((fact) => ({ type: fact.type, at: fact.at })),
    };
  }

  /** The invoices whose id starts with `prefix`, in the order they were recorded. */
  list(prefix: string): InvoiceValue[] {
    return [...this.invoices.values()].filter((invoice) => invoice.invoiceId.startsWith(prefix)).map((i) => ({ ...i }));
  }
}

/** Registers the invoices' handlers: the three commands, the point query, the streaming query and the subscription. */
export function registerInvoices(app: App, invoices: Invoices): void {
  app.commandHandler(IssueInvoice, InvoiceStatus, (command) => invoices.resolve(command));
  app.commandHandler(VoidInvoice, InvoiceStatus, (command) => invoices.void_(command.invoiceId, command.reason));
  app.commandHandler(CreditInvoice, InvoiceStatus, (command) => invoices.credit(command.invoiceId, command.reason));
  app.queryHandler(GetInvoice, Invoice, (query) => invoices.get(query.invoiceId));
  app.streamingQueryHandler(ListInvoices, Invoice, async function* (query) {
    yield* invoices.list(query.prefix);
  });
  invoices.updates = app.subscriptionQueryHandler(WatchInvoice, { initial: Invoice, update: Invoice }, (query) =>
    invoices.get(query.invoiceId),
  );
}

// --- The default processor's reactions (contracts/messages.md, "Plain event handlers") -----------------------------

type Captured = t.Infer<typeof PaymentCaptured>;
type Cancelled = t.Infer<typeof OrderCancelled>;
type Refunded = t.Infer<typeof PaymentRefunded>;

/**
 * The default processor's handler of `billing.InvoiceFailed` (contracts/messages.md, "Plain event handlers" notes that
 * example-e declares the type): the saga already settled the invoice before it published this, so nothing is applied
 * here — but the handler is what makes the hub's catalogue list the type, as every other saga-failure event is
 * handled by its own publisher (examples.PostcardFailed by example-a, stock.RestockFailed by example-b).
 */
export function registerInvoiceFailed(app: App): void {
  app.eventHandler(InvoiceFailed as unknown as MessageDefinition<t.AnyJsonShape>, async (event) => {
    const invoice = event as { invoiceId?: unknown; reason?: unknown } | null;
    console.info(`invoice ${invoice?.invoiceId ?? '?'} failed: ${invoice?.reason ?? '?'}`);
  });
}

/**
 * What example-e does with a story event besides recording it: a captured payment issues the order's invoice
 * (`inv-<orderId>`, the order's and the payment's values asked from their owners); a cancelled order voids its invoice
 * when `PENDING` or `ISSUED`; a refunded payment credits an `ISSUED` invoice and voids a `PENDING` one. An invoice the
 * instance does not know is left alone.
 */
export function invoiceReactions(invoices: Invoices): Map<string, Reaction> {
  const reactions = new Map<string, (event: never, context: HandlerContext) => unknown>();
  reactions.set('payments.PaymentCaptured', async (event: Captured) => {
    try {
      await invoices.resolve({
        invoiceId: INVOICE_PREFIX + event.orderId,
        orderId: event.orderId,
        paymentId: event.paymentId,
        customer: '',
        sku: '',
        amount: event.amount,
      });
    } catch (error) {
      // An order its owner does not know: nothing to invoice, and nothing a retry would change.
      if (!(error instanceof InvalidRequestError)) throw error;
      console.warn(`no invoice for order ${event.orderId}: ${error.message}`);
    }
  });
  reactions.set('orders.OrderCancelled', async (event: Cancelled) => {
    const invoice = invoices.invoiceOf(event.orderId);
    if (invoice !== undefined && (invoice.status === PENDING || invoice.status === ISSUED)) {
      await invoices.void_(invoice.invoiceId, ORDER_CANCELLED);
    }
  });
  reactions.set('payments.PaymentRefunded', async (event: Refunded) => {
    const invoice = invoices.invoiceOf(event.orderId);
    if (invoice?.status === ISSUED) {
      await invoices.credit(invoice.invoiceId, PAYMENT_REFUNDED);
    } else if (invoice?.status === PENDING) {
      await invoices.void_(invoice.invoiceId, PAYMENT_REFUNDED);
    }
  });
  return reactions;
}

// --- HTTP (contracts/http.md, "The story") ----------------------------------------------------------------------

/**
 * The `billing.IssueInvoice` of a `POST /invoices` body `{orderId, customer, sku, amount, invoiceId?, paymentId?}`:
 * every field of its JSON type, the strings not blank, `amount` at least 1, `invoiceId` `inv-<orderId>` and `paymentId`
 * `pay-<orderId>` when left out.
 */
export function invoiceRequest(body: Uint8Array): IssueInvoiceValue {
  const fields = new BodyFields(body, 'an invoice');
  const orderId = fields.text('orderId');
  const customer = fields.text('customer');
  const sku = fields.text('sku');
  const amount = fields.integer('amount', 1);
  const invoiceId = fields.has('invoiceId') ? fields.text('invoiceId') : INVOICE_PREFIX + orderId;
  const paymentId = fields.has('paymentId') ? fields.text('paymentId') : PAYMENT_PREFIX + orderId;
  return { invoiceId, orderId, paymentId, customer, sku, amount };
}

/** Sends `billing.IssueInvoice` with the order as routing key: `POST /invoices`, and the built-in schedule. */
export function callIssue(app: App, command: IssueInvoiceValue): Promise<InvoiceStatusValue> {
  return app.commands.send(IssueInvoice(command), InvoiceStatus, { routingKey: command.orderId });
}

/** Sends `billing.GetInvoice`: `GET /invoices/{invoiceId}`, and the built-in schedule. */
export function callGet(app: App, invoiceId: string): Promise<InvoiceValue> {
  return app.queries.send(GetInvoice({ invoiceId }), Invoice);
}

/** The reply as the handler wrote it; a 404 when the invoice is unknown to the instance that answered. */
function known<Reply extends { invoiceId: string; status: string }>(reply: Reply): Reply {
  if (reply.status === UNKNOWN) {
    throw ApiError.notFound(`no invoice ${reply.invoiceId}`);
  }
  return reply;
}

/**
 * `/invoices/**`; every request goes through the library (in-process to this instance's handlers by default, or
 * through a hub: always in the sandbox, and for the streaming and subscription queries).
 */
export function invoiceRoutes(app: App): Route[] {
  const invoiceId = (params: Readonly<Record<string, string>>) => pathId(params.invoiceId ?? '', 'invoiceId');
  return [
    route('POST', '/invoices', async (request) => json(202, await callIssue(app, invoiceRequest(request.body)))),
    route('GET', '/invoices', (request) => {
      const params = queryParams(request);
      const take = params.integer('take', 0, 0);
      const credit = params.integer('credit', 64, 1);
      return collectList(app, ListInvoices({ prefix: params.get('prefix') ?? '' }), Invoice, take, credit);
    }),
    route('GET', '/invoices/{invoiceId}', async (request) => known(await callGet(app, invoiceId(request.params)))),
    route('POST', '/invoices/{invoiceId}/void', async (request) => {
      const id = invoiceId(request.params);
      return known(
        await app.commands.send(VoidInvoice({ invoiceId: id, reason: REQUESTED }), InvoiceStatus, { routingKey: id }),
      );
    }),
    route('POST', '/invoices/{invoiceId}/credit', async (request) => {
      const id = invoiceId(request.params);
      return known(
        await app.commands.send(CreditInvoice({ invoiceId: id, reason: REQUESTED }), InvoiceStatus, { routingKey: id }),
      );
    }),
    route('GET', '/invoices/{invoiceId}/watch', (request) => {
      const id = invoiceId(request.params);
      const { wanted, waitMs } = watchParams(queryParams(request));
      return watch(app, WatchInvoice({ invoiceId: id }), Invoice, Invoice, wanted, waitMs);
    }),
  ];
}
