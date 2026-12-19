// What the unit tests share: an app on the library's in-memory stores, never connected to a hub.

import { App, MemoryEventStore, MemoryStore } from 'snodra-messaging';

/** The in-memory event store warns that it is not durable; the tests know. */
process.removeAllListeners('warning');

/**
 * An app that is never started, with a hub address nothing listens on: contracts read the registrations, and a
 * command or a query of its own type is answered in-process.
 */
export function testApp(store = new MemoryStore()) {
  return new App({ serviceName: 'example-e', hubAddress: '127.0.0.1:1' }, { store, eventStore: new MemoryEventStore() });
}

/** The events waiting in the outbox, decoded (claimed for the test, so a second call returns none of them). */
export async function pendingEvents(store) {
  const entries = await store.outbox.claim('test', 60_000, 100);
  return entries.map((entry) => ({
    type: entry.type,
    key: entry.key,
    payload: JSON.parse(new TextDecoder().decode(entry.payload)),
  }));
}

export const encoder = new TextEncoder();
