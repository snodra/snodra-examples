// The shared schemas (contracts/messages.md, "Which types have schema files"): the copies in schemas/ are
// byte-identical to contracts/schemas/, every file there is declared, and the library's contracts carry each one
// byte for byte.

import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import test from 'node:test';
import { MemoryEventStore, MemoryStore } from 'snodra-messaging';
import { DECLARED } from '../dist/messages.js';
import { build } from '../dist/service.js';
import { settingsFromEnvironment } from '../dist/settings.js';
import './support.mjs';

const CONTRACTS = new URL('../../contracts/schemas/', import.meta.url);
const SCHEMAS = new URL('../schemas/', import.meta.url);

function files(directory) {
  return readdirSync(directory)
    .filter((name) => name.endsWith('.json'))
    .sort();
}

/** Every handler the service has, registered but not started: contracts read the registrations, not a hub. */
function declaredApp() {
  const { app } = build(
    settingsFromEnvironment({}),
    { serviceName: 'example-e', hubAddress: '127.0.0.1:1' },
    { store: new MemoryStore(), eventStore: new MemoryEventStore() },
  );
  return app;
}

test('the copies are byte-identical to contracts/schemas/', () => {
  const contractFiles = files(CONTRACTS);
  assert.ok(contractFiles.length > 0, 'no schema files in contracts/schemas/');
  assert.deepEqual(files(SCHEMAS), contractFiles);
  for (const name of contractFiles) {
    assert.ok(readFileSync(new URL(name, SCHEMAS)).equals(readFileSync(new URL(name, CONTRACTS))), `${name} differs`);
  }
});

test('the app declares exactly the 36 overrides, each byte for byte', () => {
  const contractFiles = files(CONTRACTS);
  const contracts = declaredApp().contracts();
  const messages = new Map(contracts.messages.map((contract) => [contract.type, contract]));
  const events = new Map(contracts.events.map((contract) => [contract.type, contract]));

  const declaredFiles = [];
  for (const [type, { schema, response }] of DECLARED) {
    for (const [file, suffix] of [
      [schema, '.json'],
      [response, '.response.json'],
    ]) {
      if (file === undefined) continue;
      assert.equal(file, type + suffix);
      const expected = readFileSync(new URL(file, CONTRACTS));
      let actual;
      if (messages.has(type)) {
        const contract = messages.get(type);
        assert.ok(contract.shared, `${type} is registered as shared`);
        actual = suffix === '.response.json' ? contract.responseSchema : contract.payloadSchema;
      } else {
        assert.ok(events.has(type), `${type} has no contract`);
        actual = events.get(type).schema;
      }
      assert.ok(Buffer.from(actual).equals(expected), `${file} differs from the library's contract`);
      declaredFiles.push(file);
    }
  }

  assert.deepEqual(declaredFiles.sort(), contractFiles);
  // The toys' and the shared queries' 15 files, and the order story's 21: the nineteen events and OrderFacts' two.
  assert.equal(contractFiles.length, 36);

  // Every override the app declares is one of these files; its own types are generated.
  const overrides = [
    ...contracts.messages.filter((contract) => contract.schemaOverride).map((contract) => contract.type),
    ...contracts.events.filter((contract) => contract.schemaOverride).map((contract) => contract.type),
  ].sort();
  assert.deepEqual(overrides, [...DECLARED.keys()].sort());
  for (const own of ['examples.CheckPalindrome', 'examples.CountPalindromes']) {
    assert.equal(messages.get(own)?.schemaOverride, false, own);
  }
});

test('the app declares the handler of billing.InvoiceFailed', () => {
  const contracts = declaredApp().contracts();
  const events = contracts.events.map((contract) => contract.type);
  assert.ok(events.includes('billing.InvoiceFailed'), 'billing.InvoiceFailed is not among the declared events');
});
