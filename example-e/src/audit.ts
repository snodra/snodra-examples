/**
 * The audit processor (contracts/http.md, "Audit").
 *
 * `audit` is a named event processor: its own Kafka consumer group (`example-e.audit`), its own markers and dead
 * letters. It consumes every service's `examples.AuditNote`. Its handler fails on a note whose text starts with
 * `fail-` (always) or with `poison` while the failure switch is on: after the library's attempts the note becomes a
 * dead letter, and the later notes of its key are parked behind it (`SEQUENCED`) while other keys flow. A second
 * handler, registered with `replay: false`, stands for a side effect that must happen once (it would notify someone):
 * a reset replays the first handler, never it. The reset handler records each reset before the replay.
 *
 * The HTTP side publishes notes, flips the switch and lists what was handled, notified and reset; the dead letters are
 * in `deadletters.ts`. The sandbox is closed; a real service puts its own authorization in front of such endpoints.
 */

import type { App, ResetContext, t } from 'snodra-messaging';
import { ApiError, json, jsonBody, queryParams, type Route, route } from './http.js';
import { AuditNote, now } from './messages.js';

export const AUDIT_PROCESSOR = 'audit';
/** A note whose text starts with it always fails. */
export const FAIL_PREFIX = 'fail-';
/** While the switch is on, a note whose text starts with it fails. */
export const POISON_PREFIX = 'poison';

type Note = t.Infer<typeof AuditNote>;

/** A reset as `GET /audit/resets` shows it. On Kafka a segment is a partition and a position an offset. */
export interface ResetView {
  readonly operationId: string;
  readonly target: string;
  readonly ranges: readonly { readonly partition: number; readonly from: number; readonly until: number }[];
}

function number(text: string): number {
  return /^[0-9]+$/.test(text) ? Number(text) : -1;
}

export function resetView(reset: ResetContext): ResetView {
  const target = reset.target;
  let text: string;
  switch (target.kind) {
    case 'earliest':
      text = 'earliest';
      break;
    case 'latest':
      text = 'latest';
      break;
    case 'timestamp':
      text = `timestamp ${target.timestampMs}`;
      break;
    case 'positions':
      text = `offsets {${target.positions.map((p) => `${p.segment}=${p.position}`).join(', ')}}`;
      break;
  }
  return {
    operationId: reset.operationId,
    target: text,
    ranges: reset.ranges.map((range) => ({
      partition: number(range.segment),
      from: number(range.start),
      until: number(range.until),
    })),
  };
}

/** What the audit processor handled, notified and reset, and its failure switch. In memory: lost on restart. */
export class Audit {
  failing = false;
  readonly handled: Note[] = [];
  readonly notified: Note[] = [];
  readonly resets: ResetView[] = [];

  /** The processor's handler: fails a `fail-` note, and a `poison` note while the switch is on; records the others. */
  handle(note: Note): void {
    if (note.text.startsWith(FAIL_PREFIX)) {
      throw new Error(`the note ${note.text} fails on purpose`);
    }
    if (this.failing && note.text.startsWith(POISON_PREFIX)) {
      throw new Error(`the audit processor is failing on demand (key=${note.key} text=${note.text})`);
    }
    console.log(`audited key=${note.key} text=${note.text}`);
    this.handled.push({ key: note.key, text: note.text, at: note.at });
  }

  /**
   * The second handler: each note once, also when the processor attempts the note again after the first handler
   * failed on it (both run in one transaction, so a failure of either repeats both).
   */
  notify(note: Note): void {
    const known = this.notified.some((n) => n.key === note.key && n.text === note.text && n.at === note.at);
    if (!known) {
      this.notified.push({ key: note.key, text: note.text, at: note.at });
    }
  }

  /** The reset handler: records the reset (the processor keeps no projection to clear). */
  reset(reset: ResetContext): void {
    const view = resetView(reset);
    console.log(`audit reset operation=${view.operationId} target=${view.target} ranges=${view.ranges.length}`);
    this.resets.push(view);
  }
}

/** Registers the audit processor's handler, its replay-free notifier and its reset handler. */
export function registerAudit(app: App, audit: Audit): void {
  app.eventHandler(AuditNote, (note) => audit.handle(note), { processingGroup: AUDIT_PROCESSOR });
  app.eventHandler(AuditNote, (note) => audit.notify(note), { processingGroup: AUDIT_PROCESSOR, replay: false });
  app.resetHandler((reset) => audit.reset(reset), { processingGroup: AUDIT_PROCESSOR });
}

/** Publishes an `examples.AuditNote` with `at` now, keyed by `key`: `POST /audit/notes`, and the built-in schedule. */
export async function publishNote(app: App, key: string, text: string): Promise<Note> {
  const note = AuditNote({ key, text, at: now() });
  await app.events.publish(note, { key });
  return { key, text, at: note.at };
}

export function auditRoutes(app: App, audit: Audit): Route[] {
  return [
    // Publishes the note with `at` now, keyed by its key; 202 with the note.
    route('POST', '/audit/notes', async (request) => {
      const fields = jsonBody(request.body, 'a note');
      const { key, text } = fields;
      if (typeof key !== 'string' || key.trim() === '') {
        throw ApiError.badRequest('key must be a string that is not blank');
      }
      if (typeof text !== 'string') {
        throw ApiError.badRequest('text must be a string (it may be empty)');
      }
      return json(202, await publishNote(app, key, text));
    }),
    // `on` is `true` or `false`; anything else is a 400 and leaves the switch as it was.
    route('POST', '/audit/failing', (request) => {
      const on = queryParams(request).get('on');
      if (on !== 'true' && on !== 'false') {
        throw ApiError.badRequest('on must be true or false');
      }
      audit.failing = on === 'true';
      return { failing: audit.failing };
    }),
    route('GET', '/audit/handled', () => audit.handled),
    route('GET', '/audit/notified', () => audit.notified),
    route('GET', '/audit/resets', () => audit.resets),
  ];
}
