// The partner as invoicing authority (contracts/partner.md): the submit's job body, its Idempotency-Key and the
// error classification; the poll's three answers; the notification translator's de-duplication over the webhook and
// the topic alike.

import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import test from 'node:test';
import { App, InvalidRequestError, MemoryEventStore, MemoryStore, RetryableError, UnknownOutcomeError } from 'snodra-messaging';
import { InvoiceReady, NoContent, PollInvoice, SubmitInvoice } from '../dist/billing.js';
import {
  answered,
  CONNECT_TIMEOUT_MS,
  deliverNotification,
  notificationOf,
  Partner,
  PartnerRefused,
  READ_TIMEOUT_MS,
  registerPartner,
  translatePartner,
} from '../dist/partner.js';
import { encoder, pendingEvents, testApp } from './support.mjs';

/** A partner that answers exactly what the test wants and records every request it saw. */
function stubPartner(answers) {
  const seen = [];
  const transport = async (url, init) => {
    const request = {
      url,
      method: init.method,
      headers: init.headers,
      body: init.body === undefined ? undefined : JSON.parse(new TextDecoder().decode(init.body)),
    };
    seen.push(request);
    const answer = answers.shift() ?? { status: 200, body: { jobId: 'inv-1', name: 'ada', status: 'PENDING' } };
    if (answer.throw !== undefined) throw answer.throw;
    return new Response(answer.body === undefined ? '' : JSON.stringify(answer.body), {
      status: answer.status,
      headers: { 'content-type': 'application/json' },
    });
  };
  return { seen, transport };
}

function partnerOf(answers, replyWebhook = 'http://example-e:8080/partner/webhook', replyTopic = 'partner.example-e.events') {
  const { seen, transport } = stubPartner(answers);
  return { seen, partner: new Partner('http://fake-partner:8080', replyWebhook, replyTopic, transport) };
}

test('a submit posts the job with both reply targets under the idempotency key', async () => {
  const { seen, partner } = partnerOf([{ status: 200, body: { jobId: 'inv-1', status: 'ACCEPTED', duplicate: false } }]);
  await partner.submit('inv-1', 'webhook-ada', 'saga-1:0');
  assert.deepEqual(seen, [
    {
      url: 'http://fake-partner:8080/jobs',
      method: 'POST',
      headers: { 'content-type': 'application/json', 'Idempotency-Key': 'saga-1:0' },
      body: {
        jobId: 'inv-1',
        name: 'webhook-ada',
        replyWebhook: 'http://example-e:8080/partner/webhook',
        replyTopic: 'partner.example-e.events',
      },
    },
  ]);
});

test('the submit classifies the partner: never connected and 5xx retryable, another 4xx permanent, broken after send unknown', async () => {
  // The shapes Node 24's fetch raises for a connection never made: a TypeError whose cause carries the code, an
  // AggregateError when several addresses were tried, the DNS code, and the timeout signal's DOMException.
  const neverConnected = [
    new TypeError('fetch failed', {
      cause: Object.assign(new Error('connect ECONNREFUSED 127.0.0.1:59999'), { code: 'ECONNREFUSED' }),
    }),
    new TypeError('fetch failed', {
      cause: Object.assign(new AggregateError([
        Object.assign(new Error('connect ECONNREFUSED ::1:59999'), { code: 'ECONNREFUSED' }),
        Object.assign(new Error('connect ECONNREFUSED 127.0.0.1:59999'), { code: 'ECONNREFUSED' }),
      ], ''), { code: 'ECONNREFUSED' }),
    }),
    new TypeError('fetch failed', {
      cause: Object.assign(new Error('getaddrinfo ENOTFOUND no-such-host.invalid'), { code: 'ENOTFOUND' }),
    }),
    new DOMException('The operation was aborted due to timeout', 'TimeoutError'),
    new DOMException('This operation was aborted', 'AbortError'),
  ];
  for (const error of neverConnected) {
    const never = partnerOf([{ throw: error }]);
    await assert.rejects(never.partner.submit('inv-1', 'ada', 'k'), RetryableError);
  }

  // Pin the real shape live: fetch to a closed local port refuses, and that error must classify as retryable.
  const closedPort = await new Promise((resolve, reject) => {
    const server = createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      server.close((error) => (error ? reject(error) : resolve(port)));
    });
  });
  let refused;
  try {
    await fetch(`http://127.0.0.1:${closedPort}/jobs`, { method: 'POST', body: 'x', signal: AbortSignal.timeout(3000) });
  } catch (error) {
    refused = error;
  }
  assert.equal(refused?.cause?.code, 'ECONNREFUSED');
  await assert.rejects(partnerOf([{ throw: refused }]).partner.submit('inv-1', 'ada', 'k'), RetryableError);

  const server = partnerOf([{ status: 500, body: 'boom' }]);
  await assert.rejects(server.partner.submit('inv-1', 'ada', 'k'), RetryableError);

  const throttled = partnerOf([{ status: 429, body: 'later' }]);
  await assert.rejects(throttled.partner.submit('inv-1', 'ada', 'k'), RetryableError);

  const refusedJob = partnerOf([{ status: 400, body: 'not a job' }]);
  await assert.rejects(refusedJob.partner.submit('inv-1', 'ada', 'k'), PartnerRefused);

  // The connection broke after the job went out: the outcome is unknown.
  const crashed = partnerOf([{ throw: new TypeError('fetch failed', { cause: Object.assign(new Error('other side closed'), { name: 'SocketError', code: 'UND_ERR_SOCKET' }) }) }]);
  await assert.rejects(crashed.partner.submit('inv-1', 'crash-ada', 'k'), UnknownOutcomeError);
});

test('a poll reads the job once; DONE, PENDING and 404 are its three answers, and every failure is retryable', async () => {
  const { seen, partner } = partnerOf([
    { status: 200, body: { jobId: 'inv-1', name: 'poll-ada', status: 'DONE' } },
    { status: 200, body: { jobId: 'inv-1', name: 'poll-ada', status: 'PENDING' } },
    { status: 404, body: 'no such job' },
  ]);
  assert.deepEqual(await partner.status('inv-1'), { jobId: 'inv-1', name: 'poll-ada', status: 'DONE' });
  assert.deepEqual(await partner.status('inv-1'), { jobId: 'inv-1', name: 'poll-ada', status: 'PENDING' });
  assert.equal(await partner.status('inv-1'), undefined);
  // The job id is one encoded path segment.
  assert.deepEqual(
    seen.map((request) => request.url),
    ['http://fake-partner:8080/jobs/inv-1', 'http://fake-partner:8080/jobs/inv-1', 'http://fake-partner:8080/jobs/inv-1'],
  );

  for (const answer of [
    { throw: new TypeError('fetch failed') },
    { status: 503, body: 'down' },
    { status: 200, body: 'not json' },
    { status: 200, body: { name: 'x', status: 'DONE' } },
  ]) {
    const broken = partnerOf([answer]);
    await assert.rejects(broken.partner.status('inv-1'), RetryableError);
  }
});

test('the connect timeout is released at the headers: a body past 3 s but within 5 s is read, and a stalled body fails at 5 s', async () => {
  // Fast headers, body trickling past the 3 s connect budget but finishing within the 5 s read budget.
  const job = JSON.stringify({ jobId: 'inv-1', name: 'poll-ada', status: 'DONE' });
  const trickle = createServer((request, response) => {
    response.writeHead(200, { 'content-type': 'application/json' });
    response.write(job.slice(0, 10));
    setTimeout(() => response.write(job.slice(10, 20)), 1500);
    setTimeout(() => response.end(job.slice(20)), CONNECT_TIMEOUT_MS + 200);
  });
  await new Promise((resolve) => trickle.listen(0, '127.0.0.1', resolve));
  try {
    const { port } = trickle.address();
    const partner = new Partner(`http://127.0.0.1:${port}`, 'http://example-e/partner/webhook', 'partner.example-e.events');
    assert.deepEqual(await partner.status('inv-1'), { jobId: 'inv-1', name: 'poll-ada', status: 'DONE' });
  } finally {
    trickle.closeAllConnections();
    await new Promise((resolve) => trickle.close(resolve));
  }

  // Fast headers, body never completes: the read budget (5 s), not the connect budget (3 s), ends the call.
  const stalled = createServer((request, response) => {
    response.writeHead(200, { 'content-type': 'application/json' });
    response.write('{"jobId": "inv-1"');
  });
  await new Promise((resolve) => stalled.listen(0, '127.0.0.1', resolve));
  try {
    const { port } = stalled.address();
    const partner = new Partner(`http://127.0.0.1:${port}`, 'http://example-e/partner/webhook', 'partner.example-e.events');
    const started = Date.now();
    await assert.rejects(partner.status('inv-1'), RetryableError);
    const elapsed = Date.now() - started;
    assert.ok(
      elapsed >= READ_TIMEOUT_MS - 400 && elapsed < READ_TIMEOUT_MS + 1500,
      `expected the read budget (${READ_TIMEOUT_MS} ms) to end the call, took ${elapsed} ms`,
    );
  } finally {
    stalled.closeAllConnections();
    await new Promise((resolve) => stalled.close(resolve));
  }
});

const NOTIFICATION = encoder.encode(
  '{"deliveryId": "printed-inv-1-saga-1:0", "jobId": "inv-1", "name": "webhook-ada"}',
);

test('a notification needs a deliveryId, a jobId and a name, and becomes InvoiceReady', () => {
  assert.deepEqual(notificationOf(NOTIFICATION), {
    deliveryId: 'printed-inv-1-saga-1:0',
    jobId: 'inv-1',
    name: 'webhook-ada',
  });
  assert.deepEqual(answered(notificationOf(NOTIFICATION)), { invoiceId: 'inv-1', customer: 'webhook-ada' });
  for (const body of ['', 'not json', '[]', '{}', '{"deliveryId": "d", "jobId": "", "name": "x"}', '{"deliveryId": 3, "jobId": "j", "name": "x"}']) {
    assert.throws(() => notificationOf(encoder.encode(body)), InvalidRequestError, body);
  }
});

test('the translator keeps the deliveryId as the dedupe key, the same over the topic and the webhook', () => {
  assert.deepEqual(translatePartner({ payload: NOTIFICATION, source: 'partner.example-e.events', key: 'inv-1', headers: {}, segment: '0', position: '1' }), {
    event: InvoiceReady({ invoiceId: 'inv-1', customer: 'webhook-ada' }),
    dedupeKey: 'printed-inv-1-saga-1:0',
  });
  assert.throws(() => translatePartner({ payload: encoder.encode('not json'), source: '', key: undefined, headers: {}, segment: '0', position: '1' }), InvalidRequestError);
});

test('the two handlers are idempotent: the submit keeps the command key, the poll keys by job and attempt', async () => {
  const store = new MemoryStore();
  // The outbox relay is off so the test reads the poll's appended event before anything sends it.
  const app = new App(
    { serviceName: 'example-e', hubAddress: '127.0.0.1:1', outboxEnabled: false },
    { store, eventStore: new MemoryEventStore() },
  );
  const { seen, partner } = partnerOf([
    { status: 200, body: { jobId: 'inv-1', status: 'ACCEPTED', duplicate: false } },
    { status: 200, body: { jobId: 'inv-1', name: 'poll-ada', status: 'DONE' } },
  ]);
  registerPartner(app, partner, { SubmitInvoice, PollInvoice, Empty: NoContent });
  await app.start();
  try {
    for (let repeat = 0; repeat < 2; repeat += 1) {
      await app.commands.send(
        SubmitInvoice({ jobId: 'inv-1', customer: 'webhook-ada' }),
        NoContent,
        { routingKey: 'ord-1', headers: { 'idempotency-key': 'saga-1:0' } },
      );
    }
    for (let repeat = 0; repeat < 2; repeat += 1) {
      await app.commands.send(
        PollInvoice({ jobId: 'inv-1', attempt: 1 }),
        NoContent,
        { routingKey: 'ord-1', headers: { 'idempotency-key': 'poll:inv-1:1' } },
      );
    }
    // A repeated submit key or poll attempt calls the partner no more.
    assert.deepEqual(
      seen.map((request) => [request.method, request.url, request.body?.jobId]),
      [
        ['POST', 'http://fake-partner:8080/jobs', 'inv-1'],
        ['GET', 'http://fake-partner:8080/jobs/inv-1', undefined],
      ],
    );
    // The poll's DONE answer publishes InvoiceReady once, keyed by the invoice id.
    assert.deepEqual(await pendingEvents(store), [
      {
        type: 'billing.InvoiceReady',
        key: 'inv-1',
        payload: { invoiceId: 'inv-1', customer: 'poll-ada' },
      },
    ]);
  } finally {
    await app.shutdown();
  }
});

test('one deliveryId applies once over the webhook and the topic (partner:<deliveryId>)', async () => {
  const store = new MemoryStore();
  const app = testApp(store);
  let applied = 0;
  app.eventHandler(InvoiceReady, async () => {
    applied += 1;
  });
  await app.start();
  try {
    assert.equal(await deliverNotification(app, NOTIFICATION), true);
    assert.equal(applied, 1);
    assert.equal(await store.processed.exists('ingress:partner:printed-inv-1-saga-1:0'), true);

    const translated = translatePartner({
      payload: NOTIFICATION,
      source: 'partner.example-e.events',
      key: 'inv-1',
      headers: {},
      segment: '0',
      position: '1',
    });
    assert.equal(await app.acceptExternal('partner', translated.dedupeKey, translated.event), 'duplicate');
    assert.equal(applied, 1);
  } finally {
    await app.shutdown();
  }
});
