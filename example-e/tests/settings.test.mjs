// The service's own settings and the built-in schedule's (src/settings.ts), and the round values (src/schedule.ts).

import assert from 'node:assert/strict';
import test from 'node:test';
import { newRun, roundValue, seededRandom, STEPS, storyValue, toyValue } from '../dist/schedule.js';
import { scheduleSettingsFromEnvironment, settingsFromEnvironment } from '../dist/settings.js';

test('the defaults', () => {
  const settings = settingsFromEnvironment({});
  assert.equal(settings.service, 'example-e');
  assert.equal(settings.instance, 'local');
  assert.equal(settings.port, 8096);
  assert.equal(settings.neighbour, 'example-a');
  assert.equal(settings.otlpEndpoint, undefined);
  assert.equal(settings.partnerUrl, 'http://localhost:8095');
  assert.equal(settings.partnerWebhookSecret, 'dev-only-partner-webhook-secret');
  assert.equal(settings.replyWebhook, 'http://localhost:8096/partner/webhook');
  assert.equal(settings.partnerTopic, 'partner.example-e.events');
  assert.deepEqual(settings.schedule, { enabled: true, minMs: 30_000, maxMs: 60_000, minText: '30s', maxText: '60s' });
});

test('the environment wins and blank is unset', () => {
  const settings = settingsFromEnvironment({
    SNODRA_SERVICE_NAME: 'example-e',
    HOSTNAME: 'abc123',
    SERVER_PORT: '8080',
    EXAMPLES_NEIGHBOUR: 'example-d',
    SNODRA_OTLP_ENDPOINT: 'http://otel-lgtm:4317',
    PARTNER_URL: 'http://fake-partner:8080/',
    PARTNER_WEBHOOK_SECRET: 'another-shared-secret',
    PARTNER_REPLY_WEBHOOK: 'http://example-e:8080/partner/webhook/',
    PARTNER_TOPIC: ' partner.example-e.other ',
    EXAMPLES_SCHEDULE: ' ',
  });
  assert.equal(settings.instance, 'abc123');
  assert.equal(settings.port, 8080);
  assert.equal(settings.neighbour, 'example-d');
  assert.equal(settings.otlpEndpoint, 'http://otel-lgtm:4317');
  assert.equal(settings.partnerUrl, 'http://fake-partner:8080');
  assert.equal(settings.partnerWebhookSecret, 'another-shared-secret');
  assert.equal(settings.replyWebhook, 'http://example-e:8080/partner/webhook');
  assert.equal(settings.partnerTopic, 'partner.example-e.other');
  assert.equal(settings.schedule.enabled, true);
});

for (const [name, value] of [
  ['SERVER_PORT', 'eighty'],
  ['SERVER_PORT', '0'],
  ['SERVER_PORT', '70000'],
  ['EXAMPLES_NEIGHBOUR', 'example-e'],
  ['EXAMPLES_NEIGHBOUR', 'example-z'],
]) {
  test(`a wrong ${name} (${value}) is refused naming it`, () => {
    assert.throws(() => settingsFromEnvironment({ [name]: value }), new RegExp(`^Error: ${name}: `));
  });
}

test('the schedule is on, 30 s to 60 s, by default', () => {
  assert.deepEqual(scheduleSettingsFromEnvironment({}), {
    enabled: true,
    minMs: 30_000,
    maxMs: 60_000,
    minText: '30s',
    maxText: '60s',
  });
});

test('off switches the schedule off; blank is unset', () => {
  assert.equal(scheduleSettingsFromEnvironment({ EXAMPLES_SCHEDULE: 'off' }).enabled, false);
  assert.equal(scheduleSettingsFromEnvironment({ EXAMPLES_SCHEDULE: '  ' }).enabled, true);
});

test('a switch that is neither on nor off is refused', () => {
  assert.throws(() => scheduleSettingsFromEnvironment({ EXAMPLES_SCHEDULE: 'maybe' }), /^Error: EXAMPLES_SCHEDULE: /);
});

test('a duration that is none is refused', () => {
  for (const text of ['abc', '1h', '1.5s', '-1s', '10']) {
    assert.throws(
      () => scheduleSettingsFromEnvironment({ EXAMPLES_SCHEDULE_MIN: text }),
      /^Error: EXAMPLES_SCHEDULE_MIN: /,
      text,
    );
    assert.throws(
      () => scheduleSettingsFromEnvironment({ EXAMPLES_SCHEDULE_MAX: text }),
      /^Error: EXAMPLES_SCHEDULE_MAX: /,
      text,
    );
  }
});

test('a minimum above the maximum is refused naming the minimum', () => {
  assert.throws(
    () => scheduleSettingsFromEnvironment({ EXAMPLES_SCHEDULE_MIN: '90s', EXAMPLES_SCHEDULE_MAX: '60s' }),
    { message: 'EXAMPLES_SCHEDULE_MIN: 90s is greater than EXAMPLES_SCHEDULE_MAX (60s)' },
  );
});

test('milliseconds, seconds and minutes are read', () => {
  const settings = scheduleSettingsFromEnvironment({ EXAMPLES_SCHEDULE_MIN: '500ms', EXAMPLES_SCHEDULE_MAX: '2m' });
  assert.deepEqual([settings.minMs, settings.maxMs, settings.minText, settings.maxText], [500, 120_000, '500ms', '2m']);
});

test('the eleven steps, in the contract order', () => {
  assert.deepEqual(STEPS, [
    'story.command',
    'story.query',
    'toy.command',
    'toy.query',
    'ring.command',
    'ring.query',
    'inventory.scatter',
    'facts.scatter',
    'rows.stream',
    'counter.subscribe',
    'audit.note',
  ]);
});

test('a round value is the service, the run and the round', () => {
  assert.match(roundValue('example-e', newRun(), 7), /^example-e-[0-9a-f]{6}-r7$/);
  assert.ok(new Set(Array.from({ length: 20 }, newRun)).size > 1);
});

test('the toy value carries the partner prefix on example-a and example-b only', () => {
  const v = 'example-a-3fa9c1-r4';
  assert.equal(toyValue('example-a', v, 4), `webhook-${v}`);
  assert.equal(toyValue('example-b', v, 5), `poll-${v}`);
  assert.equal(toyValue('example-b', v, 6), `topic-${v}`);
  assert.equal(toyValue('example-a', v, 7), v);
  assert.equal(toyValue('example-e', v, 4), v);
});

test('the story value carries the partner prefix by r mod 4', () => {
  assert.deepEqual([4, 5, 6, 7].map((r) => storyValue('x', r)), ['webhook-x', 'poll-x', 'topic-x', 'x']);
});

test('the seeded generator repeats per seed and stays in [0, 1)', () => {
  const a = seededRandom('host-1');
  const b = seededRandom('host-1');
  const c = seededRandom('host-2');
  const drawnA = Array.from({ length: 50 }, a);
  assert.deepEqual(drawnA, Array.from({ length: 50 }, b));
  assert.notDeepEqual(drawnA, Array.from({ length: 50 }, c));
  assert.ok(drawnA.every((x) => x >= 0 && x < 1));
});
