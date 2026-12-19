// The service built and started on the library's in-memory stores, without a hub: its HTTP API answers its own toy
// in-process, sees its own events, and answers UNAVAILABLE for what needs a hub.

import assert from 'node:assert/strict';
import { once } from 'node:events';
import test from 'node:test';
import { MemoryEventStore, MemoryStore, settingsFromEnv } from 'snodra-messaging';
import { buildServer } from '../dist/http.js';
import { untilAborted } from '../dist/schedule.js';
import { build, libraryVersion } from '../dist/service.js';
import { settingsFromEnvironment } from '../dist/settings.js';
import './support.mjs';

async function waitFor(check, what, timeoutMs = 5000) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const value = await check();
    if (value) return value;
    if (Date.now() > deadline) assert.fail(`timed out waiting for ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
}

test('the service serves its own toy in-process and sees its own event', { timeout: 20_000 }, async (t) => {
  const settings = settingsFromEnvironment({ HOSTNAME: 'host-1', EXAMPLES_SCHEDULE: 'off' });
  const library = settingsFromEnv({
    SNODRA_SERVICE_NAME: 'example-e',
    SNODRA_SERVER_ENABLED: 'false',
    SNODRA_OUTBOX_POLL_INTERVAL_MS: '10',
  });
  const service = build(settings, library, { store: new MemoryStore(), eventStore: new MemoryEventStore() });
  await service.app.start();
  t.after(() => service.app.shutdown());
  const server = buildServer(service.routes, service.app);
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const base = `http://127.0.0.1:${server.address().port}`;

  const info = await (await fetch(`${base}/info`)).json();
  assert.deepEqual(info, {
    service: 'example-e',
    language: 'typescript',
    library: 'snodra-messaging',
    libraryVersion: libraryVersion(),
    instance: 'host-1',
    neighbour: 'example-a',
    rejection: null,
    throughHub: false,
  });
  assert.match(info.libraryVersion, /^\d+\.\d+\.\d+$/);

  const command = await fetch(`${base}/toy/command`, { method: 'POST', body: '{"value": "level"}' });
  assert.deepEqual(await command.json(), {
    target: 'example-e',
    type: 'examples.CheckPalindrome',
    reply: { word: 'level', palindrome: true },
  });
  const query = await (await fetch(`${base}/toy/query?value=level`)).json();
  assert.deepEqual(query, { target: 'example-e', type: 'examples.CountPalindromes', reply: { word: 'level', count: 1 } });

  const seen = await waitFor(async () => {
    const events = await (await fetch(`${base}/events/seen?type=examples.PalindromeChecked&contains=level`)).json();
    return events.length > 0 ? events : undefined;
  }, 'the PalindromeChecked event');
  assert.equal(seen[0].payload.word, 'level');
  assert.equal(seen[0].payload.palindrome, true);

  const ring = await fetch(`${base}/ring/command`, { method: 'POST', body: '{"value": "Ada"}' });
  assert.deepEqual([ring.status, (await ring.json()).error], [503, 'UNAVAILABLE']);
  const blank = await fetch(`${base}/toy/command`, { method: 'POST', body: '{"value": " "}' });
  assert.equal(blank.status, 400);

  assert.deepEqual(await (await fetch(`${base}/schedule`)).json(), {
    enabled: false,
    min: '30s',
    max: '60s',
    rounds: 0,
    last: null,
  });
  const increment = await (await fetch(`${base}/counters/visits/increment`, { method: 'POST' })).json();
  assert.deepEqual(increment, { service: 'example-e', instance: 'host-1', name: 'visits', value: 1 });
  assert.equal((await fetch(`${base}/audit/dead-letters/count`)).status, 200);
});

test('a round runs every step in order and goes on after a failed one', { timeout: 20_000 }, async (t) => {
  const settings = settingsFromEnvironment({ HOSTNAME: 'host-1' });
  const library = settingsFromEnv({ SNODRA_SERVICE_NAME: 'example-e', SNODRA_SERVER_ENABLED: 'false' });
  const service = build(settings, library, { store: new MemoryStore(), eventStore: new MemoryEventStore() });
  await service.app.start();
  t.after(() => service.app.shutdown());

  const result = await service.schedule.round(6);

  assert.equal(result.round, 6);
  assert.equal(result.outcome, 'failed');
  assert.equal(result.steps.length, 11);
  const ok = Object.fromEntries(result.steps.map((step) => [step.step, step.ok]));
  // Without a hub only what this instance answers in-process succeeds: the invoice (its lookups unanswered, the
  // command's own values are used), the toy and the audit note.
  assert.deepEqual(ok, {
    'story.command': true,
    'story.query': true,
    'toy.command': true,
    'toy.query': true,
    'ring.command': false,
    'ring.query': false,
    'inventory.scatter': false,
    'facts.scatter': false,
    'rows.stream': false,
    'counter.subscribe': false,
    'audit.note': true,
  });
  assert.match(result.steps[4].error, /^UNAVAILABLE: /);
});

test('an abort ends a pending ready() at once: the schedule and the ready log do not hold a shutdown back', { timeout: 20_000 }, async (t) => {
  // A hub nothing listens on: the registration is never confirmed, so ready() waits for its own timeout.
  const settings = settingsFromEnvironment({ HOSTNAME: 'host-1', EXAMPLES_SCHEDULE_MIN: '10ms', EXAMPLES_SCHEDULE_MAX: '10ms' });
  const library = settingsFromEnv({ SNODRA_SERVICE_NAME: 'example-e', SNODRA_SERVER_ADDRESS: '127.0.0.1:1' });
  const service = build(settings, library, { store: new MemoryStore(), eventStore: new MemoryEventStore() });
  await service.app.start();
  t.after(() => service.app.shutdown());

  const stop = new AbortController();
  const schedule = service.schedule.start(stop.signal);
  const ready = untilAborted(service.app.ready(30_000), stop.signal);
  await new Promise((resolve) => setTimeout(resolve, 200));
  const aborted = Date.now();
  stop.abort();
  const [scheduleOutcome, readyOutcome] = await Promise.allSettled([schedule, ready]);

  assert.ok(Date.now() - aborted < 500, `the abort took ${Date.now() - aborted} ms`);
  assert.equal(scheduleOutcome.status, 'fulfilled');
  assert.deepEqual(readyOutcome, { status: 'fulfilled', value: undefined });
  assert.equal(service.schedule.view().rounds, 0);
});

test('untilAborted gives the work its outcome unless the signal is aborted first', async () => {
  assert.equal(await untilAborted(Promise.resolve(7), new AbortController().signal), 7);
  await assert.rejects(untilAborted(Promise.reject(new Error('boom')), new AbortController().signal), /boom/);
  const stop = new AbortController();
  stop.abort();
  assert.equal(await untilAborted(Promise.reject(new Error('late')), stop.signal), undefined);
  assert.equal(await untilAborted(new Promise(() => undefined), stop.signal), undefined);
});
