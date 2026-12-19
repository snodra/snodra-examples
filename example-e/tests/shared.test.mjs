// The shared queries' handlers (contracts/messages.md, "Shared queries"), called as plain functions, and their answers
// against the checked-in response schemas.

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { HandlerError } from 'snodra-messaging';
import { orderFactsOf } from '../dist/facts.js';
import { INVENTORY_COUNT, Shared } from '../dist/shared.js';

function schema(file) {
  return JSON.parse(readFileSync(new URL(`../schemas/${file}`, import.meta.url), 'utf8'));
}

/** `value` has exactly the object's properties, every required one, each of its JSON type. */
function assertFits(value, document, what) {
  assert.deepEqual(Object.keys(value).sort(), Object.keys(document.properties).sort(), what);
  for (const name of document.required ?? []) {
    assert.ok(Object.hasOwn(value, name), `${what}: ${name} is required`);
  }
  for (const [name, property] of Object.entries(document.properties)) {
    const field = value[name];
    switch (property.type) {
      case 'integer':
        assert.ok(Number.isInteger(field), `${what}.${name} is an integer`);
        break;
      case 'array':
        assert.ok(Array.isArray(field), `${what}.${name} is an array`);
        break;
      default:
        assert.equal(typeof field, property.type, `${what}.${name} is a ${property.type}`);
    }
  }
}

test('inventory answers count 4 with the service, the instance and the answered count', () => {
  const shared = new Shared('example-e', 'host-1');

  const first = shared.inventory({ item: 'widget' });
  const second = shared.inventory({ item: 'bolt' });

  assert.equal(INVENTORY_COUNT, 4);
  assert.deepEqual(first, { service: 'example-e', instance: 'host-1', item: 'widget', count: 4, answered: 1 });
  assert.deepEqual(second, { service: 'example-e', instance: 'host-1', item: 'bolt', count: 4, answered: 2 });
  assertFits(first, schema('examples.Inventory.response.json'), 'InventoryLevel');
});

test('rows streams count and fails at row', async () => {
  const shared = new Shared('example-e', 'host-1');

  const rows = [];
  for await (const row of shared.rows({ count: 3 })) rows.push(row);
  assert.deepEqual(rows, [
    { service: 'example-e', instance: 'host-1', n: 1 },
    { service: 'example-e', instance: 'host-1', n: 2 },
    { service: 'example-e', instance: 'host-1', n: 3 },
  ]);
  for (const row of rows) assertFits(row, schema('examples.Rows.response.json'), 'Row');

  const none = [];
  for await (const row of shared.rows({ count: 0, failAt: 0 })) none.push(row);
  assert.deepEqual(none, []);

  const streamed = [];
  await assert.rejects(
    async () => {
      for await (const row of shared.rows({ count: 10, failAt: 3 })) streamed.push(row);
    },
    (error) => error instanceof HandlerError && error.message === 'Rows failed at row 3',
  );
  assert.deepEqual(
    streamed.map((row) => row.n),
    [1, 2],
  );
});

test('a counter subscription emits each increment', () => {
  const shared = new Shared('example-e', 'host-1');
  const open = [{ name: 'visits' }, { name: 'other' }];
  const emitted = [];
  shared.updates = {
    emit(match, update) {
      const reached = open.filter((query) => match(query)).length;
      if (reached > 0) emitted.push(update);
      return reached;
    },
  };

  const initial = shared.counterInitial({ name: 'visits' });
  assert.deepEqual(initial, { service: 'example-e', instance: 'host-1', name: 'visits', value: 0 });
  assert.deepEqual(shared.increment('visits'), { service: 'example-e', instance: 'host-1', name: 'visits', value: 1 });
  assert.deepEqual(shared.increment('visits').value, 2);
  shared.increment('unwatched');

  assert.deepEqual(emitted, [
    { service: 'example-e', instance: 'host-1', name: 'visits', value: 1 },
    { service: 'example-e', instance: 'host-1', name: 'visits', value: 2 },
  ]);
  assert.equal(shared.counterInitial({ name: 'visits' }).value, 2);

  const pair = schema('examples.WatchCounter.response.json').$defs;
  assertFits(initial, pair.initial, 'Counter');
  assertFits(emitted[0], pair.update, 'CounterChanged');
});

test('open subscriptions counts what the instance serves', () => {
  const shared = new Shared('example-e', 'host-1');
  assert.deepEqual(shared.openSubscriptions(), { service: 'example-e', instance: 'host-1', open: 0 });
  shared.served = () => 3;
  const count = shared.openSubscriptions();
  assert.equal(count.open, 3);
  assertFits(count, schema('examples.OpenSubscriptions.response.json'), 'SubscriptionCount');
});

test('the order facts know nothing yet: UNKNOWN and no facts', () => {
  const answer = orderFactsOf('example-e', 'host-1', 'o-1');
  assert.deepEqual(answer, { service: 'example-e', instance: 'host-1', orderId: 'o-1', status: 'UNKNOWN', facts: [] });
  assertFits(answer, schema('examples.OrderFacts.response.json'), 'OrderFactsAnswer');
});
