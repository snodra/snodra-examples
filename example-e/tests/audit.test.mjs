// The audit processor's handlers (contracts/http.md, "Audit"), called as plain functions, its routes, and the dead
// letters through the library's administration (src/deadletters.ts), with a fake library.

import assert from 'node:assert/strict';
import test from 'node:test';
import { ConfigurationError, InvalidRequestError, MemoryStore } from 'snodra-messaging';
import { Audit, auditRoutes, resetView } from '../dist/audit.js';
import { DeadLetterControl, deadLetterRoutes } from '../dist/deadletters.js';
import { ApiError, dispatch } from '../dist/http.js';
import { encoder, pendingEvents, testApp } from './support.mjs';

const AT = '2026-11-30T12:00:00.123Z';

function note(key, text) {
  return { key, text, at: AT };
}

/** One request through the routes, as the server answers it. */
function call(routes, method, path, body) {
  const bytes = body === undefined ? new Uint8Array() : encoder.encode(JSON.stringify(body));
  return dispatch(routes, undefined, method, new URL(path, 'http://localhost'), {}, bytes);
}

test('the audit fails on the fail- prefix, and on poison while the switch is on', () => {
  const audit = new Audit();

  assert.throws(() => audit.handle(note('k1', 'fail-1')), /fail-1/);
  audit.handle(note('k2', 'poison-1')); // the switch is off: a poison note is handled
  audit.failing = true;
  assert.throws(() => audit.handle(note('k3', 'poison-2')), /failing on demand/);
  audit.handle(note('k4', 'fine'));
  audit.failing = false;
  audit.handle(note('k5', 'poison-3'));

  assert.deepEqual(
    audit.handled.map((n) => n.text),
    ['poison-1', 'fine', 'poison-3'],
  );
});

test('the notifier records each note once', () => {
  const audit = new Audit();
  audit.notify(note('k1', 'hello'));
  audit.notify(note('k1', 'hello')); // the processor attempts the note again
  audit.notify(note('k2', 'hello'));
  assert.deepEqual(
    audit.notified.map((n) => n.key),
    ['k1', 'k2'],
  );
});

test('a reset is recorded with its target and ranges', () => {
  const audit = new Audit();
  const ranges = [
    { source: 'snodra.events', segment: '0', start: '0', until: '9' },
    { source: 'snodra.events', segment: '3', start: '4', until: '7' },
  ];
  audit.reset({ processor: 'audit', operationId: 'op-1', target: { kind: 'earliest' }, ranges });
  audit.reset({ processor: 'audit', operationId: 'op-2', target: { kind: 'timestamp', timestampMs: 1700 }, ranges: [ranges[0]] });
  audit.reset({
    processor: 'audit',
    operationId: 'op-3',
    target: {
      kind: 'positions',
      positions: [
        { segment: '0', position: '5' },
        { segment: '3', position: '2' },
      ],
    },
    ranges: [ranges[0]],
  });
  audit.reset({ processor: 'audit', operationId: 'op-4', target: { kind: 'latest' }, ranges: [] });

  assert.deepEqual(audit.resets[0], {
    operationId: 'op-1',
    target: 'earliest',
    ranges: [
      { partition: 0, from: 0, until: 9 },
      { partition: 3, from: 4, until: 7 },
    ],
  });
  assert.deepEqual(
    audit.resets.map((r) => r.target),
    ['earliest', 'timestamp 1700', 'offsets {0=5, 3=2}', 'latest'],
  );
  assert.equal(resetView({ processor: 'audit', operationId: 'op', target: { kind: 'latest' }, ranges: [] }).operationId, 'op');
});

test('POST /audit/notes publishes the note keyed by its key, 202', async () => {
  const store = new MemoryStore();
  const routes = auditRoutes(testApp(store), new Audit());

  const answer = await call(routes, 'POST', '/audit/notes', { key: 'k1', text: 'hello' });

  assert.equal(answer.status, 202);
  assert.equal(answer.body.key, 'k1');
  assert.equal(answer.body.text, 'hello');
  const [event] = await pendingEvents(store);
  assert.deepEqual([event.type, event.key, event.payload.text], ['examples.AuditNote', 'k1', 'hello']);
  assert.equal(event.payload.at, answer.body.at);
});

test('POST /audit/notes refuses a blank key and a text that is no string; text may be empty', async () => {
  const routes = auditRoutes(testApp(), new Audit());
  for (const body of [{ key: ' ', text: 'x' }, { text: 'x' }, { key: 'k', text: 3 }, { key: 3, text: 'x' }]) {
    const answer = await call(routes, 'POST', '/audit/notes', body);
    assert.equal(answer.status, 400, JSON.stringify(body));
    assert.equal(answer.body.error, 'BAD_REQUEST');
  }
  assert.equal((await call(routes, 'POST', '/audit/notes', { key: 'k', text: '' })).status, 202);
});

test('the failure switch takes true or false only', async () => {
  const audit = new Audit();
  const routes = auditRoutes(testApp(), audit);
  assert.deepEqual((await call(routes, 'POST', '/audit/failing?on=true')).body, { failing: true });
  for (const path of ['/audit/failing', '/audit/failing?on=yes']) {
    assert.equal((await call(routes, 'POST', path)).status, 400);
  }
  assert.equal(audit.failing, true);
  assert.deepEqual((await call(routes, 'POST', '/audit/failing?on=false')).body, { failing: false });
  audit.handle(note('k1', 'a'));
  assert.deepEqual((await call(routes, 'GET', '/audit/handled')).body, [note('k1', 'a')]);
  assert.deepEqual((await call(routes, 'GET', '/audit/notified')).body, []);
  assert.deepEqual((await call(routes, 'GET', '/audit/resets')).body, []);
});

// --- The dead letters ------------------------------------------------------------------------------------------

function letter(id, overrides = {}) {
  return {
    id,
    processor: id.split(':')[0],
    source: 'snodra.events',
    segment: '0',
    position: '42',
    key: 'k1',
    eventId: 'e-1',
    eventType: 'examples.AuditNote',
    headers: {},
    payload: new Uint8Array(),
    reason: 'HANDLER_FAILED',
    error: { type: 'Error', message: 'the note fail-1 fails on purpose' },
    blockedBy: undefined,
    attempts: 3,
    parkedAtMs: 2,
    lastAttemptAtMs: 2,
    expireAtMs: 0,
    replay: false,
    ...overrides,
  };
}

/** The methods of the library's `DeadLetterAdmin` the control calls, with fixed answers and call records. */
class FakeLetters {
  constructor() {
    this.all = [
      letter('default:snodra.events:1:7', {
        key: undefined,
        eventType: undefined,
        reason: 'INVALID',
        error: { type: 'Invalid', message: 'no type header' },
        attempts: 0,
        parkedAtMs: 1,
      }),
      letter('audit:snodra.events:0:42'),
      letter('audit:snodra.events:0:43', {
        reason: 'SEQUENCED',
        error: { type: 'Sequenced', message: 'an earlier letter for this key is parked: audit:snodra.events:0:42' },
        blockedBy: 'audit:snodra.events:0:42',
        attempts: 0,
        parkedAtMs: 3,
      }),
    ];
    this.retries = {
      'audit:snodra.events:0:42': { result: 'Failed', detail: 'Error: again' },
      'audit:snodra.events:0:44': { result: 'Retried', detail: '' },
    };
    this.calls = [];
    this.failure = undefined;
  }

  async list(processor, limit) {
    this.calls.push(`list ${processor} ${limit}`);
    if (this.failure !== undefined) throw this.failure;
    return this.all.filter((l) => processor === undefined || l.processor === processor).slice(0, limit);
  }

  async count(processor) {
    this.calls.push(`count ${processor}`);
    return this.all.filter((l) => processor === undefined || l.processor === processor).length;
  }

  async retry(id) {
    this.calls.push(`retry ${id}`);
    return this.retries[id] ?? { result: 'NotFound', detail: '' };
  }

  async retryAll(processor) {
    this.calls.push(`retryAll ${processor}`);
    return { retried: 1, failed: 2, blocked: 3, skipped: 4 };
  }

  async discard(id) {
    this.calls.push(`discard ${id}`);
    return id === 'audit:snodra.events:0:42';
  }
}

test('the letters are listed with the contract fields', async () => {
  const letters = await new DeadLetterControl(new FakeLetters()).list(undefined, 100);
  assert.deepEqual(letters[0], {
    id: 'default:snodra.events:1:7',
    processor: 'default',
    key: null,
    eventType: null,
    reason: 'INVALID',
    attempts: 0,
    error: 'Invalid: no type header',
    blockedBy: null,
  });
  assert.deepEqual(letters[2], {
    id: 'audit:snodra.events:0:43',
    processor: 'audit',
    key: 'k1',
    eventType: 'examples.AuditNote',
    reason: 'SEQUENCED',
    attempts: 0,
    error: 'Sequenced: an earlier letter for this key is parked: audit:snodra.events:0:42',
    blockedBy: 'audit:snodra.events:0:42',
  });
});

test('the dead-letter routes answer as the contract says', async () => {
  const fake = new FakeLetters();
  const routes = deadLetterRoutes(new DeadLetterControl(fake));

  const listed = await call(routes, 'GET', '/audit/dead-letters?processor=audit&limit=5');
  assert.deepEqual(
    listed.body.map((l) => l.id),
    ['audit:snodra.events:0:42', 'audit:snodra.events:0:43'],
  );
  assert.deepEqual((await call(routes, 'GET', '/audit/dead-letters/count')).body, { count: 3 });
  assert.deepEqual((await call(routes, 'GET', '/audit/dead-letters/count?processor=default')).body, { count: 1 });

  for (const path of [
    '/audit/dead-letters?processor=other',
    '/audit/dead-letters?limit=0',
    '/audit/dead-letters?limit=x',
    '/audit/dead-letters/count?processor=other',
  ]) {
    const answer = await call(routes, 'GET', path);
    assert.deepEqual([answer.status, answer.body.error], [400, 'BAD_REQUEST'], path);
  }
  assert.equal((await call(routes, 'POST', '/audit/dead-letters/retry-all?processor=other')).status, 400);

  const failed = await call(routes, 'POST', '/audit/dead-letters/audit:snodra.events:0:42/retry');
  assert.deepEqual([failed.status, failed.body], [200, { result: 'Failed', detail: 'Error: again' }]);
  const retried = await call(routes, 'POST', '/audit/dead-letters/audit:snodra.events:0:44/retry');
  assert.deepEqual(retried.body, { result: 'Retried', detail: null });
  // A foreign or unknown letter is a 200 NotFound, and a foreign one never reaches the library.
  const foreign = await call(routes, 'POST', '/audit/dead-letters/other:snodra.events:0:1/retry');
  assert.deepEqual([foreign.status, foreign.body], [200, { result: 'NotFound', detail: null }]);
  assert.ok(!fake.calls.includes('retry other:snodra.events:0:1'));

  const all = await call(routes, 'POST', '/audit/dead-letters/retry-all');
  assert.deepEqual(all.body, { retried: 1, failed: 2, blocked: 3, skipped: 4 });
  assert.ok(fake.calls.includes('retryAll audit'));

  const discarded = await call(routes, 'DELETE', '/audit/dead-letters/audit:snodra.events:0:42');
  assert.deepEqual([discarded.status, discarded.body], [200, undefined]);
  const unknown = await call(routes, 'DELETE', '/audit/dead-letters/audit:snodra.events:0:99');
  assert.deepEqual([unknown.status, unknown.body.error], [404, 'NOT_FOUND']);
  const foreignDiscard = await call(routes, 'DELETE', '/audit/dead-letters/other:x:0:1');
  assert.equal(foreignDiscard.status, 404);
});

test('an instance that keeps no letters, or is not running, answers UNAVAILABLE', async () => {
  for (const failure of [new ConfigurationError('dead letters are not kept'), new InvalidRequestError('not started')]) {
    const fake = new FakeLetters();
    fake.failure = failure;
    await assert.rejects(
      new DeadLetterControl(fake).list(undefined, 100),
      (error) => error instanceof ApiError && error.status === 503 && error.code === 'UNAVAILABLE',
    );
  }
});

test('the library administration of a not-started app is refused as UNAVAILABLE', async () => {
  const routes = deadLetterRoutes(new DeadLetterControl(testApp().deadLetters));
  const answer = await call(routes, 'GET', '/audit/dead-letters');
  assert.deepEqual([answer.status, answer.body.error], [503, 'UNAVAILABLE']);
});
