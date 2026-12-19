/**
 * The invoicing saga `billing.Invoicing` (contracts/messages.md, "The story's sagas"): the partner, as the invoicing
 * authority, issues the requested invoice.
 *
 * It starts on `billing.InvoiceRequested`, associated by `invoiceId`. It sends `billing.SubmitInvoice` (the job
 * `{jobId: invoiceId, name: customer}`, with this service's reply webhook and reply topic, contracts/partner.md),
 * gives the authority 30 seconds (`invoice-timeout`), and polls the job every 2 seconds (`billing.PollInvoice`,
 * attempt 1, 2, …) for a `poll-` customer only: the poll handler publishes `billing.InvoiceReady` once the job is
 * done, and a `webhook-`, `topic-` or unprefixed customer's answer arrives as `InvoiceReady` by the webhook or the
 * reply topic. Then:
 *
 * - `InvoiceReady`: cancels the deadlines; when the invoice is still `PENDING`, sets it `ISSUED` with
 *   `number` `INV-<orderId>` and publishes `billing.InvoiceIssued` keyed by `orderId`; ends either way (an invoice
 *   already `VOIDED`, `CREDITED` or `FAILED` publishes nothing);
 * - the deadline `invoice-timeout`: when the invoice is still `PENDING`, sets it `FAILED` with `reason` `TIMEOUT`
 *   and publishes `billing.InvoiceFailed`; ends;
 * - a command given up for good (`SagaCommandFailed`): when the invoice is still `PENDING`, sets it `FAILED` with
 *   `reason` the failure's name (`UNKNOWN_OUTCOME` for a `crash-` job) and publishes `billing.InvoiceFailed`; ends.
 *   Once the invoice is issued, a failed `billing.PollInvoice` (a poll sent before the answer) changes nothing: the
 *   outcome is known;
 * - `billing.InvoiceVoided` (a void on request, or the domain's own): ends without publishing anything, so a late
 *   `InvoiceReady` finds no live saga and cannot issue a voided invoice.
 *
 * The outcome is set on the invoice before the saga records its event (`Invoices.settle`), and a second outcome or
 * void that meets a status another handling of the same saga set and has not committed yet fails its handling
 * (`OutcomeRace`). Every command the saga sends carries the order as routing key.
 */

import { saga, t } from 'snodra-messaging';
import type { SagaCommandFailedValue, SagaContext, SagaDefinition } from 'snodra-messaging';
import {
  InvoiceFailed,
  InvoiceIssued,
  InvoiceReady,
  InvoiceRequested,
  InvoiceVoided,
  FAILED,
  ISSUED,
  PollInvoice,
  SubmitInvoice,
} from './billing.js';
import { type Invoices } from './invoices.js';

/** The shape value of `billing.InvoiceReady`. */
export type InvoiceReadyValue = ReturnType<typeof InvoiceReady>;

/** The saga's name. */
export const INVOICING_SAGA = 'billing.Invoicing';
/** The saga's association key: the invoice's id. */
export const ASSOCIATION = 'invoiceId';
/** What the authority has from the saga's start, in seconds (PARTNER_TIMEOUT). */
export const PARTNER_TIMEOUT_MS = 30_000;
/** How often the saga polls the authority, in seconds (POLL_EVERY). */
export const POLL_EVERY_MS = 2000;
/** The customer prefix of a job the saga polls (contracts/partner.md, "How the partner answers"). */
const POLL_PREFIX = 'poll-';
/** The deadline names. */
export const INVOICE_TIMEOUT = 'invoice-timeout';
export const POLL_INVOICE = 'poll-invoice';
/** The reason of a timeout. */
export const REASON_TIMEOUT = 'TIMEOUT';
/** The wire name of the poll command, as a `SagaCommandFailed` names it. */
const POLL_INVOICE_TYPE = 'billing.PollInvoice';

/** The saga's state: the invoice, its order and customer, and the polls sent. */
export interface InvoicingState {
  invoiceId: string;
  orderId: string;
  customer: string;
  polls: number;
}

/**
 * The invoicing saga. Its outcomes are set on `invoices` (`Invoices.settle`), so the invoice's status and its
 * event always agree. The definition is built by a function that closes over the invoices of this app's instance.
 */
export function invoicingSaga(invoices: Invoices): SagaDefinition<InvoicingState> {
  return saga(INVOICING_SAGA, {
    state: t.object({
      invoiceId: t.string(),
      orderId: t.string(),
      customer: t.string(),
      polls: t.integer(),
    }),
  })
    .initial(() => ({ invoiceId: '', orderId: '', customer: '', polls: 0 }))
    .start(InvoiceRequested, { association: 'invoiceId' }, (state, event, ctx) => {
      state.invoiceId = event.invoiceId;
      state.orderId = event.orderId;
      state.customer = event.customer;
      ctx.send(SubmitInvoice({ jobId: event.invoiceId, customer: event.customer }), {
        routingKey: event.orderId,
      });
      ctx.deadlines.schedule(INVOICE_TIMEOUT, { afterMs: PARTNER_TIMEOUT_MS });
      if (event.customer.startsWith(POLL_PREFIX)) {
        ctx.deadlines.schedule(POLL_INVOICE, { afterMs: POLL_EVERY_MS });
      }
    })
    .on(InvoiceReady, { association: 'invoiceId' }, (state, event, ctx) => {
      ctx.deadlines.cancelAll(INVOICE_TIMEOUT);
      ctx.deadlines.cancelAll(POLL_INVOICE);
      const at = invoices.settle(state.invoiceId, ISSUED);
      if (at === undefined) {
        // The invoice is final from outside the saga (VOIDED, CREDITED, FAILED) or unknown: nothing is published.
        ctx.end();
        return;
      }
      const invoice = invoices.get(state.invoiceId);
      ctx.publish(
        InvoiceIssued({
          invoiceId: state.invoiceId,
          orderId: state.orderId,
          customer: invoice.customer,
          sku: invoice.sku,
          amount: invoice.amount,
          number: invoice.number,
          at,
        }),
        { key: state.orderId },
      );
      ctx.end();
    })
    .on(InvoiceVoided, { association: 'invoiceId', end: true }, () => {
      // A void ends the instance: a late InvoiceReady finds no live saga and issues nothing.
    })
    .deadline(INVOICE_TIMEOUT, { end: true }, (state: InvoicingState, _deadline: undefined, ctx: SagaContext) => {
      fail(invoices, state, ctx, REASON_TIMEOUT);
    })
    .deadline(
      POLL_INVOICE,
      {},
      (state: InvoicingState, _deadline: undefined, ctx: SagaContext) => {
        state.polls += 1;
        ctx.send(PollInvoice({ jobId: state.invoiceId, attempt: state.polls }), { routingKey: state.orderId });
        ctx.deadlines.schedule(POLL_INVOICE, { afterMs: POLL_EVERY_MS });
      },
    )
    .commandFailed({ end: true }, (state, notice, ctx) => {
      if (invoices.get(state.invoiceId).status === ISSUED && notice.commandType === POLL_INVOICE_TYPE) {
        // A poll recorded before the answer and given up after it: the outcome is known already.
        console.info(
          `invoice ${state.invoiceId} is issued: a failed poll (${notice.commandType}) changes nothing`,
        );
        return;
      }
      fail(invoices, state, ctx, notice.reason);
    });
}

/** Sets the invoice `FAILED` with `reason` and publishes `billing.InvoiceFailed`, unless it is final or unknown. */
function fail(invoices: Invoices, state: InvoicingState, ctx: SagaContext, reason: string): void {
  const at = invoices.settle(state.invoiceId, FAILED, reason);
  if (at === undefined) {
    console.info(`invoice ${state.invoiceId} is final or unknown: it is not failed with ${reason}`);
    return;
  }
  ctx.publish(
    InvoiceFailed({ invoiceId: state.invoiceId, orderId: state.orderId, reason, at }),
    { key: state.orderId },
  );
}

/** The failure notice of a command the saga relay gave up. */
export type { SagaCommandFailedValue };
