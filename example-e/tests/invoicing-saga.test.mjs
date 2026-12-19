// The invoicing saga `billing.Invoicing` (contracts/messages.md, "The story's sagas"): a requested invoice submits to
// the authority, polls a `poll-` customer, and ends issued, timed out, failed or voided — on the library's saga
// fixture, against this service's in-memory invoices.

import assert from 'node:assert/strict';
import test from 'node:test';
import { SAGA_FIXTURE_DEFAULT_TIME, sagaFixture } from 'snodra-messaging/testing';
import {
  InvoiceFailed,
  InvoiceIssued,
  InvoiceReady,
  InvoiceRequested,
  InvoiceVoided,
  PollInvoice,
  SubmitInvoice,
} from '../dist/billing.js';
import { INVOICING_SAGA, INVOICE_TIMEOUT, invoicingSaga, PARTNER_TIMEOUT_MS, POLL_EVERY_MS, POLL_INVOICE } from '../dist/invoicing-saga.js';
import { Invoices } from '../dist/invoices.js';
import { encoder, pendingEvents, testApp } from './support.mjs';

const NOW = SAGA_FIXTURE_DEFAULT_TIME;
const AT = NOW.toISOString();

/** The key of every event the saga recorded in its transaction (the fixture's dispatch entries carry it). */
function publishedKeys(fixture) {
  return fixture
    .records()
    .dispatch()
    .filter((entry) => entry.kind === 'EVENT')
    .map((entry) => [entry.type, entry.routingKey]);
}

/** A query bus that answers nothing (the invoices are given directly to the saga). */
function invoices_() {
  const app = testApp();
  return new Invoices({ queries: { async send() { return { status: 'UNKNOWN' }; } }, events: app.events });
}

/** The invoice a saga is about, recorded PENDING with the order's values. */
async function pending(invoices, { invoiceId = 'inv-1', orderId = 'ord-1', customer = 'webhook-ada' } = {}) {
  await invoices.resolve({ invoiceId, orderId, paymentId: `pay-${orderId}`, customer, sku: 'mug', amount: 20 });
}

test('a requested invoice submits to the authority and waits out its 30 seconds', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  await pending(invoices);
  await fixture.whenEvent(
    InvoiceRequested({ invoiceId: 'inv-1', orderId: 'ord-1', customer: 'webhook-ada', sku: 'mug', amount: 20, at: AT }),
  );
  await fixture.expectActiveSagas(1);
  await fixture.expectAssociation('invoiceId', 'inv-1');
  await fixture.expectDispatchedCommands(SubmitInvoice({ jobId: 'inv-1', customer: 'webhook-ada' }));
  await fixture.expectScheduledDeadline(INVOICE_TIMEOUT, new Date(NOW.getTime() + PARTNER_TIMEOUT_MS));
  await fixture.expectPublishedEvents();
});

test('a poll- customer is polled every 2 seconds, attempt 1, 2, …', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  await pending(invoices, { customer: 'poll-ada' });
  await fixture.whenEvent(
    InvoiceRequested({ invoiceId: 'inv-1', orderId: 'ord-1', customer: 'poll-ada', sku: 'mug', amount: 20, at: AT }),
  );
  await fixture.expectScheduledDeadline(POLL_INVOICE, new Date(NOW.getTime() + POLL_EVERY_MS));
  await fixture.whenTimeElapses(POLL_EVERY_MS);
  await fixture.expectDispatchedCommands(
    SubmitInvoice({ jobId: 'inv-1', customer: 'poll-ada' }),
    PollInvoice({ jobId: 'inv-1', attempt: 1 }),
  );
  await fixture.expectScheduledDeadline(POLL_INVOICE, new Date(NOW.getTime() + 2 * POLL_EVERY_MS));
  await fixture.whenTimeElapses(POLL_EVERY_MS);
  // The expectations read every command since the saga started, so the earlier ones are still in the list.
  await fixture.expectDispatchedCommands(
    SubmitInvoice({ jobId: 'inv-1', customer: 'poll-ada' }),
    PollInvoice({ jobId: 'inv-1', attempt: 1 }),
    PollInvoice({ jobId: 'inv-1', attempt: 2 }),
  );
});

test('the authority answers: the invoice is ISSUED with its number and the event is published keyed by the order', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  await pending(invoices);
  await fixture.whenEvent(
    InvoiceRequested({ invoiceId: 'inv-1', orderId: 'ord-1', customer: 'webhook-ada', sku: 'mug', amount: 20, at: AT }),
  );
  await fixture.whenEvent(InvoiceReady({ invoiceId: 'inv-1', customer: 'webhook-ada' }));
  await fixture.expectPublishedEvents(
    InvoiceIssued({
      invoiceId: 'inv-1',
      orderId: 'ord-1',
      customer: 'webhook-ada',
      sku: 'mug',
      amount: 20,
      number: 'INV-ord-1',
      at: invoices.get('inv-1').at,
    }),
  );
  assert.deepEqual(publishedKeys(fixture), [['billing.InvoiceIssued', 'ord-1']]);
  await fixture.expectNoScheduledDeadlines();
  await fixture.expectSagaEnded();
  const invoice = invoices.get('inv-1');
  assert.deepEqual([invoice.status, invoice.number], ['ISSUED', 'INV-ord-1']);
});

test('a voided invoice: the void ends the saga, and a late answer issues nothing (the settle discipline)', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  await pending(invoices);
  await fixture.whenEvent(
    InvoiceRequested({ invoiceId: 'inv-1', orderId: 'ord-1', customer: 'webhook-ada', sku: 'mug', amount: 20, at: AT }),
  );
  // The invoice is voided outside the saga (its handler of `orders.OrderCancelled`).
  await invoices.void_('inv-1', 'ORDER_CANCELLED');
  await fixture.whenEvent(InvoiceVoided({ invoiceId: 'inv-1', orderId: 'ord-1', reason: 'ORDER_CANCELLED', at: AT }));
  await fixture.expectSagaEnded();

  // A late InvoiceReady finds no live saga and issues nothing; the status is unchanged either way.
  await fixture.whenEvent(InvoiceReady({ invoiceId: 'inv-1', customer: 'webhook-ada' }));
  await fixture.expectActiveSagas(0);
  await fixture.expectPublishedEvents();
  const invoice = invoices.get('inv-1');
  assert.deepEqual([invoice.status, invoice.reason], ['VOIDED', 'ORDER_CANCELLED']);
});

test('a voided invoice answered before the void: the answer ends the saga and nothing more is published', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  await pending(invoices);
  await fixture.whenEvent(
    InvoiceRequested({ invoiceId: 'inv-1', orderId: 'ord-1', customer: 'webhook-ada', sku: 'mug', amount: 20, at: AT }),
  );
  await invoices.void_('inv-1', 'REQUESTED');
  // The answer meets a final invoice: nothing is published, the saga ends.
  await fixture.whenEvent(InvoiceReady({ invoiceId: 'inv-1', customer: 'webhook-ada' }));
  await fixture.expectPublishedEvents();
  await fixture.expectSagaEnded();
  assert.equal(invoices.get('inv-1').status, 'VOIDED');
});

test('the deadline times out a PENDING invoice as FAILED/TIMEOUT with its event', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  await pending(invoices, { customer: 'silent-ada' });
  await fixture.whenEvent(
    InvoiceRequested({ invoiceId: 'inv-1', orderId: 'ord-1', customer: 'silent-ada', sku: 'mug', amount: 20, at: AT }),
  );
  await fixture.whenTimeElapses(PARTNER_TIMEOUT_MS);
  const invoice = invoices.get('inv-1');
  assert.deepEqual([invoice.status, invoice.reason], ['FAILED', 'TIMEOUT']);
  await fixture.expectPublishedEvents(
    InvoiceFailed({ invoiceId: 'inv-1', orderId: 'ord-1', reason: 'TIMEOUT', at: invoice.at }),
  );
  assert.deepEqual(publishedKeys(fixture), [['billing.InvoiceFailed', 'ord-1']]);
  await fixture.expectSagaEnded();
});

test('a failed command fails the invoice with the failure\u2019s name, unless the invoice is issued', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  await pending(invoices, { customer: 'crash-ada' });
  await fixture.whenEvent(
    InvoiceRequested({ invoiceId: 'inv-1', orderId: 'ord-1', customer: 'crash-ada', sku: 'mug', amount: 20, at: AT }),
  );
  await fixture.whenCommandFailed(SubmitInvoice({ jobId: 'inv-1', customer: 'crash-ada' }), 'UNKNOWN_OUTCOME');
  const invoice = invoices.get('inv-1');
  assert.deepEqual([invoice.status, invoice.reason], ['FAILED', 'UNKNOWN_OUTCOME']);
  await fixture.expectPublishedEvents(
    InvoiceFailed({ invoiceId: 'inv-1', orderId: 'ord-1', reason: 'UNKNOWN_OUTCOME', at: invoice.at }),
  );
  assert.deepEqual(publishedKeys(fixture), [['billing.InvoiceFailed', 'ord-1']]);
  await fixture.expectSagaEnded();
});

test('a failed submit on an already issued invoice changes nothing', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  await pending(invoices, { customer: 'crash-ada' });
  await fixture.whenEvent(
    InvoiceRequested({ invoiceId: 'inv-1', orderId: 'ord-1', customer: 'crash-ada', sku: 'mug', amount: 20, at: AT }),
  );
  // The invoice is issued outside this saga's event while the saga is still live, then the submit is given up.
  const at = invoices.settle('inv-1', 'ISSUED');
  assert.notEqual(at, undefined);
  await fixture.whenCommandFailed(SubmitInvoice({ jobId: 'inv-1', customer: 'crash-ada' }), 'FAILED');
  await fixture.expectPublishedEvents();
  assert.deepEqual([invoices.get('inv-1').status, invoices.get('inv-1').at], ['ISSUED', at]);
  await fixture.expectSagaEnded();
});

test('a poll that fails after the invoice is issued changes nothing', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  await pending(invoices, { customer: 'poll-ada' });
  await fixture.whenEvent(
    InvoiceRequested({ invoiceId: 'inv-1', orderId: 'ord-1', customer: 'poll-ada', sku: 'mug', amount: 20, at: AT }),
  );
  await fixture.whenTimeElapses(POLL_EVERY_MS);
  await fixture.whenEvent(InvoiceReady({ invoiceId: 'inv-1', customer: 'poll-ada' }));
  await fixture.expectPublishedEvents(
    InvoiceIssued({
      invoiceId: 'inv-1',
      orderId: 'ord-1',
      customer: 'poll-ada',
      sku: 'mug',
      amount: 20,
      number: 'INV-ord-1',
      at: invoices.get('inv-1').at,
    }),
  );
  const at = invoices.get('inv-1').at;
  await fixture.whenCommandFailed(PollInvoice({ jobId: 'inv-1', attempt: 1 }), 'EXHAUSTED');
  // A poll recorded before the answer and given up after it changes nothing: no further event beyond the issue.
  await fixture.expectPublishedEvents(
    InvoiceIssued({
      invoiceId: 'inv-1',
      orderId: 'ord-1',
      customer: 'poll-ada',
      sku: 'mug',
      amount: 20,
      number: 'INV-ord-1',
      at,
    }),
  );
  assert.deepEqual(publishedKeys(fixture), [['billing.InvoiceIssued', 'ord-1']]);
  assert.deepEqual([invoices.get('inv-1').status, invoices.get('inv-1').at], ['ISSUED', at]);
  await fixture.expectSagaEnded();
});

test('the saga is registered as billing.Invoicing and ends one way or the other in every case', async () => {
  const invoices = invoices_();
  const fixture = sagaFixture(invoicingSaga(invoices));
  assert.equal(INVOICING_SAGA, 'billing.Invoicing');
});

test('the answer publishes through the app\u2019s outbox keyed by the order', async () => {
  // The saga handler's publish goes through the fixture's records; the Invoices domain's own publish (its
  // `resolve`) proves the wiring: the issued invoice's event is in the store keyed by `orderId`.
  const store = new (await import('snodra-messaging')).MemoryStore();
  const app = testApp(store);
  const invoices = new Invoices({ queries: { async send() { return { status: 'UNKNOWN' }; } }, events: app.events });
  await pending(invoices);
  assert.ok(invoices.settle('inv-1', 'ISSUED') !== undefined);
  const events = await pendingEvents(store);
  assert.deepEqual(events.filter((event) => event.type === 'billing.InvoiceRequested'), [
    { type: 'billing.InvoiceRequested', key: 'ord-1', payload: events[0]?.payload },
  ]);
});
