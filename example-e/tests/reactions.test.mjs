// The default processor's reactions to the story (contracts/messages.md, "Plain event handlers"): example-e issues an
// invoice for a captured payment, voids it for a cancelled order, credits or voids it for a refunded payment, and
// records every event it sees.

import assert from 'node:assert/strict';
import test from 'node:test';
import { EventsSeen } from '../dist/events.js';
import { Invoices, invoiceReactions } from '../dist/invoices.js';
import { pendingEvents, testApp } from './support.mjs';
import { MemoryStore } from 'snodra-messaging';

const AT = '2026-11-30T12:00:00.123Z';

function setup() {
  const store = new MemoryStore();
  const app = testApp(store);
  const sent = [];
  const queries = {
    async send(request) {
      sent.push(request);
      if (request.orderId !== undefined) {
        return { orderId: request.orderId, status: 'PLACED', customer: 'ada', sku: 'mug', quantity: 1 };
      }
      return { paymentId: request.paymentId, status: 'UNKNOWN', amount: 0 };
    },
  };
  const invoices = new Invoices({ queries, events: app.events });
  const seen = new EventsSeen();
  const reactions = invoiceReactions(invoices);
  /** What the default processor's handler of `type` does: record, then react. */
  const deliver = async (type, payload) => {
    seen.add(type, payload);
    await reactions.get(type)?.(payload, undefined);
  };
  return { store, invoices, seen, deliver, sent };
}

const captured = { paymentId: 'pay-ord-1', orderId: 'ord-1', amount: 30, at: AT };
const refunded = { paymentId: 'pay-ord-1', orderId: 'ord-1', amount: 30, at: AT };
const cancelled = { orderId: 'ord-1', reason: 'PAYMENT_DECLINED', detail: '', at: AT };

test('the reactions are the three of example-e', () => {
  assert.deepEqual(
    [...invoiceReactions(new Invoices({ queries: {}, events: {} })).keys()].sort(),
    ['orders.OrderCancelled', 'payments.PaymentCaptured', 'payments.PaymentRefunded'],
  );
});

test('a captured payment issues the order\u2019s invoice, once', async () => {
  const { store, invoices, seen, deliver, sent } = setup();

  await deliver('payments.PaymentCaptured', captured);
  const invoice = invoices.get('inv-ord-1');
  assert.deepEqual(
    [invoice.status, invoice.orderId, invoice.paymentId, invoice.customer, invoice.sku, invoice.amount],
    ['PENDING', 'ord-1', 'pay-ord-1', 'ada', 'mug', 30],
  );
  assert.deepEqual(sent, [{ orderId: 'ord-1' }, { paymentId: 'pay-ord-1' }]);
  assert.deepEqual(
    (await pendingEvents(store)).map((event) => [event.type, event.key]),
    [['billing.InvoiceRequested', 'ord-1']],
  );

  await deliver('payments.PaymentCaptured', captured);
  assert.equal(sent.length, 2);
  assert.deepEqual(await pendingEvents(store), []);
  assert.deepEqual(
    seen.seen('payments.PaymentCaptured').map((event) => event.payload),
    [captured, captured],
  );
});

test('a cancelled order voids a PENDING or ISSUED invoice, and nothing else', async () => {
  const { store, invoices, seen, deliver } = setup();

  await deliver('orders.OrderCancelled', cancelled); // no invoice: nothing
  assert.equal(invoices.get('inv-ord-1').status, 'UNKNOWN');

  await deliver('payments.PaymentCaptured', captured);
  await pendingEvents(store);
  await deliver('orders.OrderCancelled', cancelled);
  const voided = invoices.get('inv-ord-1');
  assert.deepEqual([voided.status, voided.reason], ['VOIDED', 'ORDER_CANCELLED']);
  assert.deepEqual(
    (await pendingEvents(store)).map((event) => [event.type, event.key, event.payload.reason]),
    [['billing.InvoiceVoided', 'ord-1', 'ORDER_CANCELLED']],
  );
  assert.deepEqual(
    invoices.facts('ord-1').facts.map((fact) => [fact.type, fact.at]),
    [['billing.InvoiceVoided', voided.at]],
  );

  // An ISSUED one too.
  await deliver('payments.PaymentCaptured', { ...captured, paymentId: 'pay-ord-2', orderId: 'ord-2' });
  invoices.settle('inv-ord-2', 'ISSUED');
  await deliver('orders.OrderCancelled', { ...cancelled, orderId: 'ord-2' });
  assert.equal(invoices.get('inv-ord-2').status, 'VOIDED');

  // A final one is left as it is.
  await pendingEvents(store);
  await deliver('orders.OrderCancelled', cancelled);
  assert.deepEqual(await pendingEvents(store), []);
  assert.equal(seen.seen('orders.OrderCancelled').length, 4);
});

test('a refunded payment credits an ISSUED invoice and voids a PENDING one', async () => {
  const { store, invoices, seen, deliver } = setup();

  await deliver('payments.PaymentRefunded', refunded); // no invoice: nothing
  assert.equal(invoices.get('inv-ord-1').status, 'UNKNOWN');

  await deliver('payments.PaymentCaptured', captured);
  invoices.settle('inv-ord-1', 'ISSUED');
  await pendingEvents(store);
  await deliver('payments.PaymentRefunded', refunded);
  const credited = invoices.get('inv-ord-1');
  assert.deepEqual(
    [credited.status, credited.reason, credited.creditNoteId],
    ['CREDITED', 'PAYMENT_REFUNDED', 'cn-ord-1'],
  );
  assert.deepEqual(
    (await pendingEvents(store)).map((event) => [event.type, event.key, event.payload.creditNoteId]),
    [['billing.CreditNoteIssued', 'ord-1', 'cn-ord-1']],
  );
  assert.deepEqual(
    invoices.facts('ord-1').facts.map((fact) => fact.type),
    ['billing.InvoiceIssued', 'billing.CreditNoteIssued'],
  );

  const second = { ...refunded, paymentId: 'pay-ord-2', orderId: 'ord-2' };
  await deliver('payments.PaymentCaptured', { ...captured, paymentId: 'pay-ord-2', orderId: 'ord-2' });
  await pendingEvents(store);
  await deliver('payments.PaymentRefunded', second);
  const voided = invoices.get('inv-ord-2');
  assert.deepEqual([voided.status, voided.reason], ['VOIDED', 'PAYMENT_REFUNDED']);
  assert.deepEqual(
    (await pendingEvents(store)).map((event) => [event.type, event.payload.reason]),
    [['billing.InvoiceVoided', 'PAYMENT_REFUNDED']],
  );

  // A credited or voided invoice is left as it is.
  await deliver('payments.PaymentRefunded', refunded);
  await deliver('payments.PaymentRefunded', second);
  assert.deepEqual(await pendingEvents(store), []);
  assert.equal(seen.seen('payments.PaymentRefunded').length, 5);
});

test('the shared billing events are recorded and change nothing', async () => {
  const { store, invoices, seen, deliver } = setup();
  await deliver('payments.PaymentCaptured', captured);
  await pendingEvents(store);
  const issued = {
    invoiceId: 'inv-ord-1',
    orderId: 'ord-1',
    customer: 'ada',
    sku: 'mug',
    amount: 30,
    number: 'INV-ord-1',
    at: AT,
  };
  await deliver('billing.InvoiceIssued', issued);
  await deliver('billing.InvoiceVoided', { invoiceId: 'inv-ord-1', orderId: 'ord-1', reason: 'REQUESTED', at: AT });
  assert.equal(invoices.get('inv-ord-1').status, 'PENDING');
  assert.deepEqual(invoices.facts('ord-1').facts, []);
  assert.deepEqual(await pendingEvents(store), []);
  assert.deepEqual(seen.seen('billing.InvoiceIssued', 'INV-ord-1')[0].payload, issued);
});
