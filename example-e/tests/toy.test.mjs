// The palindrome toy (src/palindrome.ts) and the ring's wire-name messages (src/ring.ts).

import assert from 'node:assert/strict';
import test from 'node:test';
import { isPalindrome, Palindromes } from '../dist/palindrome.js';
import { OWNER, RING, RingCaller, toyOf, WIRE_MESSAGES, wireCommand, wireQuery } from '../dist/ring.js';
import { pendingEvents, testApp } from './support.mjs';
import { MemoryStore } from 'snodra-messaging';

test('a palindrome reads the same reversed, in code points', () => {
  assert.equal(isPalindrome('level'), true);
  assert.equal(isPalindrome('Ada'), false); // case counts: "A" is not "a"
  assert.equal(isPalindrome('ada'), true);
  assert.equal(isPalindrome('ab'), false);
  assert.equal(isPalindrome('a'), true);
  // One astral code point is two UTF-16 units: reversed by units it would not match itself.
  assert.equal(isPalindrome('😀'), true);
  assert.equal(isPalindrome('😀x😀'), true);
  assert.equal(isPalindrome('😀x😁'), false);
});

test('a check replies, counts per word and publishes PalindromeChecked keyed by the word', async () => {
  const store = new MemoryStore();
  const toy = new Palindromes(testApp(store));

  assert.deepEqual(await toy.check({ word: 'level' }), { word: 'level', palindrome: true });
  assert.deepEqual(await toy.check({ word: 'ab' }), { word: 'ab', palindrome: false });
  await toy.check({ word: 'level' });

  assert.deepEqual(toy.count({ word: 'level' }), { word: 'level', count: 2 });
  assert.deepEqual(toy.count({ word: 'ab' }), { word: 'ab', count: 1 });
  assert.deepEqual(toy.count({ word: 'never' }), { word: 'never', count: 0 });

  const events = await pendingEvents(store);
  assert.deepEqual(
    events.map((event) => [event.type, event.key, event.payload.word, event.payload.palindrome]),
    [
      ['examples.PalindromeChecked', 'level', 'level', true],
      ['examples.PalindromeChecked', 'ab', 'ab', false],
      ['examples.PalindromeChecked', 'level', 'level', true],
    ],
  );
  assert.match(events[0].payload.at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/);
});

test('the ring is the five toys in order', () => {
  assert.deepEqual(
    RING.map((toy) => toy.owner),
    ['example-a', 'example-b', 'example-c', 'example-d', 'example-e'],
  );
  assert.equal(toyOf('example-a').commandType, 'examples.SendGreeting');
  assert.equal(toyOf('example-a').queryType, 'examples.CountGreetings');
  assert.equal(toyOf(OWNER).field, 'word');
  assert.throws(() => toyOf('example-z'));
});

test('a wire message is its one field', () => {
  assert.deepEqual(wireCommand(toyOf('example-a'), 'Ada'), { name: 'Ada' });
  assert.deepEqual(wireQuery(toyOf('example-b'), 'Ada'), { text: 'Ada' });
  assert.deepEqual(wireCommand(toyOf('example-d'), 'Ada'), { caller: 'Ada' });
});

test('only the other services\u2019 toys have wire-name definitions', () => {
  assert.deepEqual([...WIRE_MESSAGES.keys()].sort(), [
    'examples.CountFlips',
    'examples.CountGreetings',
    'examples.CountRolls',
    'examples.FlipCoin',
    'examples.Reverse',
    'examples.RollDice',
    'examples.SendGreeting',
    'examples.Shout',
  ]);
  assert.throws(() => wireCommand(toyOf(OWNER), 'Ada'));
});

test('example-e is not its own neighbour', () => {
  assert.throws(() => new RingCaller(testApp(), 'example-e', 'example-e'), /not its own neighbour/);
  assert.doesNotThrow(() => new RingCaller(testApp(), 'example-e', 'example-a'));
});
