// The partner as invoicing authority (contracts/partner.md): the submit's job body, its Idempotency-Key and the
// error classification; the poll's three answers; the notification translator's de-duplication over the webhook and
// the topic alike.

import assert from 'node:assert/strict';
import test from 'node:test';
import { InvalidRequestError, RetryableError, UnknownOutcomeError } from 'snodra-messaging';
import { InvoiceReady, NoContent, PollInvoice, SubmitInvoice } from '../dist/billing.js';
import {
  answered,
  notificationOf,
  Partner,
  PartnerRefused,
  registerPartner,
  translatePartner,
} from '../dist/partner.js';
import { encoder, testApp } from './support.mjs';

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
  // A refused connection: the request never reached the partner.
  const refused = new TypeError('fetch failed', { cause: Object.assign(new Error('connect ECONNREFUSED'), { name: 'ConnectionRefusedError' }) });
  const never = partnerOf([{ throw: refused }]);
  await assert.rejects(never.partner.submit('inv-1', 'ada', 'k'), RetryableError);

  const server = partnerOf([{ status: 500, body: 'boom' }]);
  await assert.rejects(server.partner.submit('inv-1', 'ada', 'k'), RetryableError);

  const throttled = partnerOf([{ status: 429, body: 'later' }]);
  await assert.rejects(throttled.partner.submit('inv-1', 'ada', 'k'), RetryableError);

  const refusedJob = partnerOf([{ status: 400, body: 'not a job' }]);
  await assert.rejects(refusedJob.partner.submit('inv-1', 'ada', 'k'), PartnerRefused);

  // The connection broke after the job went out: the outcome is unknown.
  const crashed = partnerOf([{ throw: new TypeError('fetch failed', { cause: Object.assign(new Error('socket hang up'), { name: 'SocketError' }) }) }]);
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
  const app = testApp();
  const { seen, partner } = partnerOf([
    { status: 200, body: { jobId: 'inv-1', status: 'ACCEPTED', duplicate: false } },
    { status: 200, body: { jobId: 'inv-1', name: 'poll-ada', status: 'DONE' } },
  ]);
  registerPartner(app, partner, { SubmitInvoice, PollInvoice, Empty: NoContent });
  await app.start();
  try {
    await app.commands.send(
      SubmitInvoice({ jobId: 'inv-1', customer: 'webhook-ada' }),
      NoContent,
      { routingKey: 'ord-1', headers: { 'idempotency-key': 'saga-1:0' } },
    );
    await app.commands.send(
      PollInvoice({ jobId: 'inv-1', attempt: 1 }),
      NoContent,
      { routingKey: 'ord-1', headers: { 'idempotency-key': 'poll:inv-1:1' } },
    );
    assert.deepEqual(
      seen.map((request) => [request.method, request.url, request.body?.jobId]),
      [
        ['POST', 'http://fake-partner:8080/jobs', 'inv-1'],
        ['GET', 'http://fake-partner:8080/jobs/inv-1', undefined],
      ],
    );
  } finally {
    await app.shutdown();
  }
});
