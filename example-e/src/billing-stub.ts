/**
 * TODO(invoices): a placeholder for the invoice domain, which replaces this file wholesale. The schedule's two story
 * steps call these functions; until the domain is in, both fail and only those two steps of a round fail.
 */

/** What `story.command` sends: the `billing.IssueInvoice` body. */
export interface IssueInvoice {
  readonly invoiceId: string;
  readonly orderId: string;
  readonly paymentId: string;
  readonly customer: string;
  readonly sku: string;
  readonly amount: number;
}

/** The two calls of the schedule's story steps. */
export interface InvoiceSteps {
  /** Issues the invoice (the `billing.IssueInvoice` command path): its id and status. */
  resolve(command: IssueInvoice): Promise<{ invoiceId: string; status: string }>;
  /** The invoice `invoiceId`, `status` `UNKNOWN` when this instance does not know it. */
  get(invoiceId: string): { invoiceId: string; status: string };
}

export const invoices: InvoiceSteps = {
  resolve(): Promise<{ invoiceId: string; status: string }> {
    return Promise.reject(new Error('not implemented: the invoice domain is not in yet'));
  },
  get(): { invoiceId: string; status: string } {
    throw new Error('not implemented: the invoice domain is not in yet');
  },
};
