// example-e's answer to examples.OrderFacts (contracts/messages.md, "The order facts"): the status of the order's
// invoice and the shared billing events this instance published for the order, oldest first.

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { orderFactsOf } from '../dist/facts.js';
import { Invoices } from '../dist/invoices.js';

const responseSchema = JSON.parse(
  readFileSync(new URL('../schemas/examples.OrderFacts.response.json', import.meta.url), 'utf8'),
);

function invoices() {
  const queries = {
    async send(request) {
      return request.orderId !== undefined
        ? { orderId: request.orderId, status: 'UNKNOWN' }
        : { paymentId: request.paymentId, status: 'UNKNOWN' };
    },
  };
  return new Invoices({ queries, events: { publish: async () => undefined } });
}

const command = (invoiceId, orderId) => ({
  invoiceId,
  orderId,
  paymentId: `pay-${orderId}`,
  customer: 'ada',
  sku: 'mug',
  amount: 3,
});

test('an issued then voided order answers VOIDED with its two facts, oldest first', async () => {
  const billing = invoices();
  await billing.resolve(command('inv-ord-1', 'ord-1'));
  const issuedAt = billing.settle('inv-ord-1', 'ISSUED');
  await billing.void_('inv-ord-1', 'ORDER_CANCELLED');
  const voidedAt = billing.get('inv-ord-1').at;

  const answer = orderFactsOf('example-e', 'host-1', 'ord-1', billing);
  assert.deepEqual(answer, {
    service: 'example-e',
    instance: 'host-1',
    orderId: 'ord-1',
    status: 'VOIDED',
    facts: [
      { type: 'billing.InvoiceIssued', at: issuedAt },
      { type: 'billing.InvoiceVoided', at: voidedAt },
    ],
  });
  assert.deepEqual(Object.keys(answer).sort(), Object.keys(responseSchema.properties).sort());
});

test('an order with no invoice answers UNKNOWN and no facts', () => {
  assert.deepEqual(orderFactsOf('example-e', 'host-1', 'ord-none', invoices()), {
    service: 'example-e',
    instance: 'host-1',
    orderId: 'ord-none',
    status: 'UNKNOWN',
    facts: [],
  });
});

test('a pending invoice has no facts; the invoice of the order is inv-<orderId>, else the last one recorded', async () => {
  const billing = invoices();
  await billing.resolve(command('custom-1', 'ord-2'));
  billing.settle('custom-1', 'FAILED', 'TIMEOUT');
  await billing.resolve(command('custom-2', 'ord-2'));
  assert.equal(orderFactsOf('example-e', 'h', 'ord-2', billing).status, 'PENDING');
  assert.deepEqual(orderFactsOf('example-e', 'h', 'ord-2', billing).facts, []);

  await billing.resolve(command('inv-ord-2', 'ord-2'));
  billing.settle('inv-ord-2', 'ISSUED');
  await billing.resolve(command('custom-3', 'ord-2'));
  assert.equal(orderFactsOf('example-e', 'h', 'ord-2', billing).status, 'ISSUED');
});
