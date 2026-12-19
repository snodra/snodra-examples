// The invoices (contracts/messages.md, "Billing (example-e)"; contracts/http.md, "The story"): each command's rule
// against a stubbed query bus, the outcome a saga sets, the list, the watch's updates, the handlers on the in-memory
// stores and the HTTP routes.

import assert from 'node:assert/strict';
import test from 'node:test';
import { InvalidRequestError, MemoryEventStore, MemoryStore, NeverSentError, settingsFromEnv } from 'snodra-messaging';
import { dispatch } from '../dist/http.js';
import { Invoices, invoiceRequest, invoiceRoutes, OutcomeRace, registerInvoices } from '../dist/invoices.js';
import { encoder, pendingEvents, testApp } from './support.mjs';

const AT = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/;

/** A query bus whose owners answer from `orders` and `payments` (by id); an id in neither answers `UNKNOWN`. */
function stubQueries({ orders = {}, payments = {}, fail = false } = {}) {
  const sent = [];
  return {
    sent,
    async send(request, reply, options) {
      sent.push({ request, reply: reply.type, routingKey: options?.routingKey });
      if (fail) throw new NeverSentError('no hub took it');
      if (request.orderId !== undefined) {
        return orders[request.orderId] ?? { orderId: request.orderId, status: 'UNKNOWN', customer: '', sku: '' };
      }
      return payments[request.paymentId] ?? { paymentId: request.paymentId, status: 'UNKNOWN', amount: 0 };
    },
  };
}

/** The invoices on a stubbed query bus and an app's outbox (never started). */
function setup(lookups = {}) {
  const store = new MemoryStore();
  const app = testApp(store);
  const queries = stubQueries(lookups);
  const invoices = new Invoices({ queries, events: app.events });
  return { store, app, queries, invoices };
}

const KNOWN = {
  orders: { 'ord-1': { orderId: 'ord-1', status: 'PLACED', customer: 'webhook-ada', sku: 'mug-blue', quantity: 2 } },
  payments: { 'pay-ord-1': { paymentId: 'pay-ord-1', orderId: 'ord-1', status: 'CAPTURED', amount: 20 } },
};

function issue(overrides = {}) {
  return {
    invoiceId: 'inv-ord-1',
    orderId: 'ord-1',
    paymentId: 'pay-ord-1',
    customer: '',
    sku: '',
    amount: 0,
    ...overrides,
  };
}

/** Sets the invoice ISSUED as the saga would. */
function issued(invoices, invoiceId = 'inv-ord-1') {
  assert.notEqual(invoices.settle(invoiceId, 'ISSUED'), undefined);
}

class Emitter {
  constructor(open) {
    this.open = open.map((invoiceId) => ({ invoiceId }));
    this.emitted = [];
  }

  emit(match, update) {
    const reached = this.open.filter((query) => match(query)).length;
    if (reached) this.emitted.push(structuredClone(update));
    return reached;
  }
}

test('a fresh invoice takes the known order and payment, is PENDING and requested once', async () => {
  const { store, queries, invoices } = setup(KNOWN);

  assert.deepEqual(await invoices.resolve(issue({ customer: 'x', sku: 'y', amount: 5 })), {
    invoiceId: 'inv-ord-1',
    status: 'PENDING',
  });
  assert.deepEqual(
    queries.sent.map((s) => [s.reply, s.request, s.routingKey]),
    [
      ['orders.Order', { orderId: 'ord-1' }, 'ord-1'],
      ['payments.Payment', { paymentId: 'pay-ord-1' }, 'ord-1'],
    ],
  );
  const invoice = invoices.get('inv-ord-1');
  assert.match(invoice.at, AT);
  assert.deepEqual(invoice, {
    invoiceId: 'inv-ord-1',
    orderId: 'ord-1',
    paymentId: 'pay-ord-1',
    customer: 'webhook-ada',
    sku: 'mug-blue',
    amount: 20,
    status: 'PENDING',
    number: '',
    reason: '',
    creditNoteId: '',
    at: invoice.at,
  });
  const events = await pendingEvents(store);
  assert.deepEqual(events, [
    {
      type: 'billing.InvoiceRequested',
      key: 'ord-1',
      payload: {
        invoiceId: 'inv-ord-1',
        orderId: 'ord-1',
        customer: 'webhook-ada',
        sku: 'mug-blue',
        amount: 20,
        at: invoice.at,
      },
    },
  ]);

  // A second resolve replies the current status, asks nobody and publishes nothing.
  issued(invoices);
  assert.deepEqual(await invoices.resolve(issue()), { invoiceId: 'inv-ord-1', status: 'ISSUED' });
  assert.equal(queries.sent.length, 2);
  assert.deepEqual(await pendingEvents(store), []);
});

test('an owner that answers UNKNOWN or fails leaves the command\u2019s own values', async () => {
  for (const lookups of [{}, { fail: true }]) {
    const { invoices } = setup(lookups);
    assert.deepEqual(await invoices.resolve(issue({ customer: 'ada', sku: 'mug', amount: 7 })), {
      invoiceId: 'inv-ord-1',
      status: 'PENDING',
    });
    const invoice = invoices.get('inv-ord-1');
    assert.deepEqual([invoice.customer, invoice.sku, invoice.amount], ['ada', 'mug', 7]);
  }
});

test('a missing fallback is INVALID_REQUEST, and so is a blank id; nothing is recorded', async () => {
  const { store, invoices } = setup();
  for (const overrides of [
    { customer: ' ', sku: 'mug', amount: 7 },
    { customer: 'ada', sku: '', amount: 7 },
    { customer: 'ada', sku: 'mug', amount: 0 },
    { invoiceId: ' ', customer: 'ada', sku: 'mug', amount: 7 },
    { orderId: '', customer: 'ada', sku: 'mug', amount: 7 },
    { paymentId: ' ', customer: 'ada', sku: 'mug', amount: 7 },
  ]) {
    await assert.rejects(invoices.resolve(issue(overrides)), InvalidRequestError, JSON.stringify(overrides));
  }
  assert.deepEqual(invoices.list(''), []);
  assert.deepEqual(await pendingEvents(store), []);
});

test('a missing fallback after a failed lookup fails with the lookup\u2019s error', async () => {
  const { invoices } = setup({ fail: true });
  await assert.rejects(invoices.resolve(issue()), NeverSentError);
  assert.equal(invoices.get('inv-ord-1').status, 'UNKNOWN');
});

test('a noinvoice- customer is PENDING and never requested', async () => {
  const { store, invoices } = setup();
  assert.deepEqual(await invoices.resolve(issue({ customer: 'noinvoice-ada', sku: 'mug', amount: 3 })), {
    invoiceId: 'inv-ord-1',
    status: 'PENDING',
  });
  assert.equal(invoices.get('inv-ord-1').customer, 'noinvoice-ada');
  assert.deepEqual(await pendingEvents(store), []);
});

test('a request that cannot be published is taken back and fails retryable', async () => {
  const queries = stubQueries(KNOWN);
  let failing = true;
  const published = [];
  const events = {
    async publish(event, options) {
      if (failing) throw new Error('the outbox is down');
      published.push([event, options]);
    },
  };
  const invoices = new Invoices({ queries, events });
  const emitter = new Emitter(['inv-ord-1']);
  invoices.updates = emitter;

  await assert.rejects(invoices.resolve(issue()), (error) => {
    assert.match(error.message, /billing\.InvoiceRequested of inv-ord-1 could not be published: the outbox is down/);
    assert.equal(error.code, 'HANDLER_ERROR');
    return true;
  });
  assert.equal(invoices.get('inv-ord-1').status, 'UNKNOWN');
  assert.deepEqual(
    emitter.emitted.map((invoice) => invoice.status),
    ['PENDING', 'UNKNOWN'],
  );

  failing = false;
  assert.equal((await invoices.resolve(issue())).status, 'PENDING');
  assert.equal(published.length, 1);
});

test('void: unknown is UNKNOWN; PENDING and ISSUED become VOIDED once; a final status is kept', async () => {
  const { store, invoices } = setup(KNOWN);
  assert.deepEqual(await invoices.void_('inv-x', 'REQUESTED'), { invoiceId: 'inv-x', status: 'UNKNOWN' });

  await invoices.resolve(issue());
  await pendingEvents(store);
  assert.deepEqual(await invoices.void_('inv-ord-1', 'ORDER_CANCELLED'), { invoiceId: 'inv-ord-1', status: 'VOIDED' });
  const voided = invoices.get('inv-ord-1');
  assert.deepEqual([voided.status, voided.reason], ['VOIDED', 'ORDER_CANCELLED']);
  assert.match(voided.at, AT);
  assert.deepEqual(await pendingEvents(store), [
    {
      type: 'billing.InvoiceVoided',
      key: 'ord-1',
      payload: { invoiceId: 'inv-ord-1', orderId: 'ord-1', reason: 'ORDER_CANCELLED', at: voided.at },
    },
  ]);

  // Final: unchanged, nothing published.
  assert.deepEqual(await invoices.void_('inv-ord-1', 'REQUESTED'), { invoiceId: 'inv-ord-1', status: 'VOIDED' });
  assert.equal(invoices.get('inv-ord-1').reason, 'ORDER_CANCELLED');
  assert.deepEqual(await pendingEvents(store), []);

  // ISSUED becomes VOIDED too.
  await invoices.resolve(issue({ invoiceId: 'inv-2' }));
  issued(invoices, 'inv-2');
  await pendingEvents(store);
  assert.deepEqual(await invoices.void_('inv-2', 'REQUESTED'), { invoiceId: 'inv-2', status: 'VOIDED' });
  assert.deepEqual(
    (await pendingEvents(store)).map((event) => event.type),
    ['billing.InvoiceVoided'],
  );
});

test('credit: unknown is UNKNOWN; ISSUED becomes CREDITED with cn-<orderId>; any other status is kept', async () => {
  const { store, invoices } = setup(KNOWN);
  assert.deepEqual(await invoices.credit('inv-x', 'REQUESTED'), { invoiceId: 'inv-x', status: 'UNKNOWN' });

  await invoices.resolve(issue());
  await pendingEvents(store);
  assert.deepEqual(await invoices.credit('inv-ord-1', 'REQUESTED'), { invoiceId: 'inv-ord-1', status: 'PENDING' });
  assert.deepEqual(await pendingEvents(store), []);

  issued(invoices);
  assert.deepEqual(await invoices.credit('inv-ord-1', 'PAYMENT_REFUNDED'), {
    invoiceId: 'inv-ord-1',
    status: 'CREDITED',
  });
  const credited = invoices.get('inv-ord-1');
  assert.deepEqual(
    [credited.status, credited.reason, credited.creditNoteId, credited.number],
    ['CREDITED', 'PAYMENT_REFUNDED', 'cn-ord-1', 'INV-ord-1'],
  );
  assert.deepEqual(await pendingEvents(store), [
    {
      type: 'billing.CreditNoteIssued',
      key: 'ord-1',
      payload: {
        creditNoteId: 'cn-ord-1',
        invoiceId: 'inv-ord-1',
        orderId: 'ord-1',
        amount: 20,
        reason: 'PAYMENT_REFUNDED',
        at: credited.at,
      },
    },
  ]);

  await invoices.resolve(issue({ invoiceId: 'inv-2' }));
  await invoices.void_('inv-2', 'REQUESTED');
  await pendingEvents(store);
  assert.deepEqual(await invoices.credit('inv-2', 'REQUESTED'), { invoiceId: 'inv-2', status: 'VOIDED' });
  assert.deepEqual(await pendingEvents(store), []);
});

test('a void or credit that cannot be published is taken back', async () => {
  let failing = false;
  const events = {
    async publish() {
      if (failing) throw new Error('down');
    },
  };
  const invoices = new Invoices({ queries: stubQueries(KNOWN), events });
  await invoices.resolve(issue());
  failing = true;
  await assert.rejects(invoices.void_('inv-ord-1', 'REQUESTED'), /billing\.InvoiceVoided of inv-ord-1/);
  assert.deepEqual([invoices.get('inv-ord-1').status, invoices.get('inv-ord-1').reason], ['PENDING', '']);
  issued(invoices);
  await assert.rejects(invoices.credit('inv-ord-1', 'REQUESTED'), /billing\.CreditNoteIssued of inv-ord-1/);
  const kept = invoices.get('inv-ord-1');
  assert.deepEqual([kept.status, kept.reason, kept.creditNoteId], ['ISSUED', '', '']);
  // The facts of the events never published are gone too: only the saga's InvoiceIssued is left.
  assert.deepEqual(
    invoices.facts('ord-1').facts.map((fact) => fact.type),
    ['billing.InvoiceIssued'],
  );
});

test('an unknown invoice is the all-empty UNKNOWN shape with the asked id', () => {
  const { invoices } = setup();
  assert.deepEqual(invoices.get('inv-nobody'), {
    invoiceId: 'inv-nobody',
    orderId: '',
    paymentId: '',
    customer: '',
    sku: '',
    amount: 0,
    status: 'UNKNOWN',
    number: '',
    reason: '',
    creditNoteId: '',
    at: '',
  });
});

test('settle: the saga\u2019s outcome once, the same again, never over a final status, a race fails', async () => {
  const { invoices } = setup(KNOWN);
  assert.equal(invoices.settle('inv-x', 'ISSUED'), undefined);
  assert.throws(() => invoices.settle('inv-x', 'VOIDED'), /no outcome/);

  await invoices.resolve(issue());
  const at = invoices.settle('inv-ord-1', 'ISSUED');
  assert.match(at, AT);
  const invoice = invoices.get('inv-ord-1');
  assert.deepEqual([invoice.status, invoice.number, invoice.at], ['ISSUED', 'INV-ord-1', at]);
  // The handler attempted again: the same at.
  assert.equal(invoices.settle('inv-ord-1', 'ISSUED'), at);
  // Another outcome of the same saga, not committed yet.
  assert.throws(() => invoices.settle('inv-ord-1', 'FAILED', 'TIMEOUT'), OutcomeRace);

  await invoices.resolve(issue({ invoiceId: 'inv-2' }));
  const failedAt = invoices.settle('inv-2', 'FAILED', 'TIMEOUT');
  assert.deepEqual([invoices.get('inv-2').status, invoices.get('inv-2').reason], ['FAILED', 'TIMEOUT']);
  assert.equal(invoices.settle('inv-2', 'FAILED', 'TIMEOUT'), failedAt);
  assert.throws(() => invoices.settle('inv-2', 'FAILED', 'EXHAUSTED'), OutcomeRace);
  assert.throws(() => invoices.settle('inv-2', 'ISSUED'), OutcomeRace);

  // Voided from outside the saga: nothing to publish.
  await invoices.resolve(issue({ invoiceId: 'inv-3' }));
  await invoices.void_('inv-3', 'ORDER_CANCELLED');
  assert.equal(invoices.settle('inv-3', 'ISSUED'), undefined);
  assert.equal(invoices.get('inv-3').status, 'VOIDED');
});

test('the list is in insertion order, filtered by prefix', async () => {
  const { invoices } = setup(KNOWN);
  for (const id of ['inv-b', 'inv-a', 'other-1']) {
    await invoices.resolve(issue({ invoiceId: id }));
  }
  assert.deepEqual(
    invoices.list('').map((invoice) => invoice.invoiceId),
    ['inv-b', 'inv-a', 'other-1'],
  );
  assert.deepEqual(
    invoices.list('inv-').map((invoice) => invoice.invoiceId),
    ['inv-b', 'inv-a'],
  );
});

test('every status change reaches the invoice\u2019s watchers', async () => {
  const { invoices } = setup(KNOWN);
  const emitter = new Emitter(['inv-ord-1']);
  invoices.updates = emitter;
  await invoices.resolve(issue());
  await invoices.resolve(issue({ invoiceId: 'inv-other' }));
  issued(invoices);
  await invoices.credit('inv-ord-1', 'REQUESTED');
  assert.deepEqual(
    emitter.emitted.map((invoice) => [invoice.invoiceId, invoice.status]),
    [
      ['inv-ord-1', 'PENDING'],
      ['inv-ord-1', 'ISSUED'],
      ['inv-ord-1', 'CREDITED'],
    ],
  );
});

test('the handlers answer in-process on the in-memory stores', async (t) => {
  const library = settingsFromEnv({ SNODRA_SERVICE_NAME: 'example-e', SNODRA_SERVER_ENABLED: 'false' });
  const { App } = await import('snodra-messaging');
  const store = new MemoryStore();
  const app = new App(library, { store, eventStore: new MemoryEventStore() });
  const invoices = new Invoices(app);
  registerInvoices(app, invoices);
  await app.start();
  t.after(() => app.shutdown());
  const routes = invoiceRoutes(app);
  const call = async (method, path, body) => {
    const bytes = body === undefined ? new Uint8Array() : encoder.encode(JSON.stringify(body));
    return dispatch(routes, app, method, new URL(path, 'http://localhost'), {}, bytes);
  };

  // The owners do not answer (no hub): the body's values are used.
  const posted = await call('POST', '/invoices', { orderId: 'ord-1', customer: 'ada', sku: 'mug', amount: 4 });
  assert.deepEqual(posted, { status: 202, body: { invoiceId: 'inv-ord-1', status: 'PENDING' } });
  const got = await call('GET', '/invoices/inv-ord-1');
  assert.equal(got.status, 200);
  assert.deepEqual(
    [got.body.paymentId, got.body.customer, got.body.sku, got.body.amount, got.body.status],
    ['pay-ord-1', 'ada', 'mug', 4, 'PENDING'],
  );
  assert.equal((await call('GET', '/invoices/inv-none')).status, 404);
  assert.equal((await call('GET', '/invoices/inv-none')).body.error, 'NOT_FOUND');

  // A streaming query and a subscription always go through a hub: none here.
  const listed = await call('GET', '/invoices?prefix=inv-');
  assert.deepEqual([listed.status, listed.body.error], [503, 'UNAVAILABLE']);
  const watched = await call('GET', '/invoices/inv-ord-1/watch?timeoutMs=200');
  assert.deepEqual([watched.status, watched.body.error], [503, 'UNAVAILABLE']);

  assert.deepEqual(await call('POST', '/invoices/inv-ord-1/credit'), {
    status: 200,
    body: { invoiceId: 'inv-ord-1', status: 'PENDING' },
  });
  assert.deepEqual(await call('POST', '/invoices/inv-ord-1/void'), {
    status: 200,
    body: { invoiceId: 'inv-ord-1', status: 'VOIDED' },
  });
  assert.equal(invoices.get('inv-ord-1').reason, 'REQUESTED');
  assert.equal((await call('POST', '/invoices/inv-none/void')).status, 404);
  assert.equal((await call('POST', '/invoices/inv-none/credit')).status, 404);

  for (const body of [
    { customer: 'ada', sku: 'mug', amount: 4 },
    { orderId: ' ', customer: 'ada', sku: 'mug', amount: 4 },
    { orderId: 'o', sku: 'mug', amount: 4 },
    { orderId: 'o', customer: 'ada', amount: 4 },
    { orderId: 'o', customer: 'ada', sku: 'mug', amount: 0 },
    { orderId: 'o', customer: 'ada', sku: 'mug', amount: 1.5 },
    { orderId: 'o', customer: 'ada', sku: 'mug', amount: 4, invoiceId: ' ' },
    { orderId: 'o', customer: 'ada', sku: 'mug', amount: 4, paymentId: 3 },
  ]) {
    const answer = await call('POST', '/invoices', body);
    assert.deepEqual([answer.status, answer.body.error], [400, 'BAD_REQUEST'], JSON.stringify(body));
  }
  assert.equal((await call('GET', '/invoices?take=-1')).status, 400);
  assert.equal((await call('GET', '/invoices?credit=0')).status, 400);
  assert.equal((await call('GET', '/invoices/inv-ord-1/watch?updates=-1')).status, 400);
});

test('the request body takes its defaults', () => {
  assert.deepEqual(invoiceRequest(encoder.encode('{"orderId": "o", "customer": "c", "sku": "s", "amount": 2}')), {
    invoiceId: 'inv-o',
    orderId: 'o',
    paymentId: 'pay-o',
    customer: 'c',
    sku: 's',
    amount: 2,
  });
  assert.deepEqual(
    invoiceRequest(
      encoder.encode('{"orderId": "o", "customer": "c", "sku": "s", "amount": 2, "invoiceId": "i", "paymentId": "p"}'),
    ),
    { invoiceId: 'i', orderId: 'o', paymentId: 'p', customer: 'c', sku: 's', amount: 2 },
  );
});
