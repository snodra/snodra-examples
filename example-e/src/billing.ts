/**
 * The message types of the invoice domain (contracts/messages.md, "Billing (example-e)") besides the three shared
 * billing events, which every service declares and which are in `messages.ts` with their checked-in schemas. These are
 * example-e's own: no other service declares them, so the library generates their documents.
 *
 * The two lookups the `billing.IssueInvoice` handler sends (`orders.GetOrder`, `payments.GetPayment`) are other
 * services' types: their replies are read as any JSON, only the fields the invoice needs taken from them.
 */

import { message, t } from 'snodra-messaging';

export { CreditNoteIssued, InvoiceIssued, InvoiceVoided } from './messages.js';

/** The statuses of an invoice; `UNKNOWN` is that of an invoice the instance does not know. */
export const UNKNOWN = 'UNKNOWN';
export const PENDING = 'PENDING';
export const ISSUED = 'ISSUED';
export const VOIDED = 'VOIDED';
export const CREDITED = 'CREDITED';
export const FAILED = 'FAILED';

const invoiceShape = t.object({
  invoiceId: t.string(),
  orderId: t.string(),
  paymentId: t.string(),
  customer: t.string(),
  sku: t.string(),
  amount: t.integer(),
  status: t.string(),
  number: t.string(),
  reason: t.string(),
  creditNoteId: t.string(),
  at: t.string(),
});

// --- Replies: a documentation name only --------------------------------------------------------------------------

export const Invoice = message('billing.Invoice', { shape: invoiceShape });
export const InvoiceStatus = message('billing.InvoiceStatus', {
  shape: t.object({ invoiceId: t.string(), status: t.string() }),
});

// --- Commands ---------------------------------------------------------------------------------------------------

export const IssueInvoice = message('billing.IssueInvoice', {
  shape: t.object({
    invoiceId: t.string(),
    orderId: t.string(),
    paymentId: t.string(),
    customer: t.string(),
    sku: t.string(),
    amount: t.integer(),
  }),
});
export const VoidInvoice = message('billing.VoidInvoice', {
  shape: t.object({ invoiceId: t.string(), reason: t.string() }),
});
export const CreditInvoice = message('billing.CreditInvoice', {
  shape: t.object({ invoiceId: t.string(), reason: t.string() }),
});

// --- Queries ----------------------------------------------------------------------------------------------------

export const GetInvoice = message('billing.GetInvoice', { shape: t.object({ invoiceId: t.string() }) });
export const ListInvoices = message('billing.ListInvoices', { shape: t.object({ prefix: t.string() }) });
export const WatchInvoice = message('billing.WatchInvoice', { shape: t.object({ invoiceId: t.string() }) });

// --- The private events -----------------------------------------------------------------------------------------

export const InvoiceRequested = message('billing.InvoiceRequested', {
  shape: t.object({
    invoiceId: t.string(),
    orderId: t.string(),
    customer: t.string(),
    sku: t.string(),
    amount: t.integer(),
    at: t.string(),
  }),
});
export const InvoiceReady = message('billing.InvoiceReady', {
  shape: t.object({ invoiceId: t.string(), customer: t.string() }),
});
export const InvoiceFailed = message('billing.InvoiceFailed', {
  shape: t.object({ invoiceId: t.string(), orderId: t.string(), reason: t.string(), at: t.string() }),
});

// --- The partner commands -------------------------------------------------------------------------------------

export const SubmitInvoice = message('billing.SubmitInvoice', {
  shape: t.object({ jobId: t.string(), customer: t.string() }),
});
export const PollInvoice = message('billing.PollInvoice', {
  shape: t.object({ jobId: t.string(), attempt: t.integer() }),
});
/** The reply of the two partner commands: no content (`{}`). */
export const NoContent = message('billing.NoContent', { shape: t.object({}) });
export type InvoiceReadyValue = t.Infer<typeof InvoiceReady>;

// --- The lookups, other services' types -------------------------------------------------------------------------

export const GetOrder = message('orders.GetOrder', { shape: t.object({ orderId: t.string() }) });
/** `orders.GetOrder`'s reply, any JSON: example-a's `Order`. */
export const Order = message('orders.Order', { shape: t.anyJson() });
export const GetPayment = message('payments.GetPayment', { shape: t.object({ paymentId: t.string() }) });
/** `payments.GetPayment`'s reply, any JSON: example-c's `Payment`. */
export const Payment = message('payments.Payment', { shape: t.anyJson() });

export type InvoiceValue = t.Infer<typeof Invoice>;
export type InvoiceStatusValue = t.Infer<typeof InvoiceStatus>;
export type IssueInvoiceValue = t.Infer<typeof IssueInvoice>;
