/**
 * The six toy events and the nineteen story events, consumed by this service's `default` processor: every service's,
 * so this instance sees its own palindrome checks and, across the ring, everyone else's toys and the whole story. It
 * keeps the last `EVENTS_KEPT` in memory, newest last, for `GET /events/seen?type=&contains=` (contracts/http.md).
 * A story event may also have a reaction of the service's (`Reaction`), run after it is recorded.
 */

import type { App, HandlerContext, MessageDefinition, t } from 'snodra-messaging';
import { queryParams, type Route, route } from './http.js';
import { STORY_EVENTS, TOY_EVENTS } from './messages.js';

/** How many events an instance keeps. */
export const EVENTS_KEPT = 200;

/** One event seen: its wire type and its payload as the library read it. */
export interface SeenEvent {
  readonly type: string;
  readonly payload: unknown;
}

/** Whether any string value of `value`, at any depth, contains `text` (case-sensitive). */
function hasStringContaining(value: unknown, text: string): boolean {
  if (typeof value === 'string') {
    return value.includes(text);
  }
  if (Array.isArray(value)) {
    return value.some((item) => hasStringContaining(item, text));
  }
  if (value !== null && typeof value === 'object') {
    return Object.values(value).some((item) => hasStringContaining(item, text));
  }
  return false;
}

/** The toy and story events seen, newest last. */
export class EventsSeen {
  private readonly events: SeenEvent[] = [];

  /** Keeps `payload` under its wire type, dropping the oldest beyond `EVENTS_KEPT`. */
  add(type: string, payload: unknown): void {
    this.events.push({ type, payload: structuredClone(payload) });
    if (this.events.length > EVENTS_KEPT) {
      this.events.splice(0, this.events.length - EVENTS_KEPT);
    }
  }

  /**
   * The events kept, of exactly `type` when given, and with a string value anywhere in the payload that contains
   * `contains` when given.
   */
  seen(type?: string, contains?: string): SeenEvent[] {
    return this.events.filter(
      (event) =>
        (type === undefined || event.type === type) &&
        (contains === undefined || hasStringContaining(event.payload, contains)),
    );
  }
}

/** What the service does with an event besides recording it (contracts/messages.md, "Plain event handlers"). */
export type Reaction = (event: never, context: HandlerContext) => unknown;

/** The event types the default processor consumes: the six toy events and the nineteen story events. */
export const SEEN_EVENTS: readonly MessageDefinition[] = [...TOY_EVENTS, ...STORY_EVENTS];

/**
 * Registers one handler per toy and story event in the default processor (25): it records the event, then runs the
 * type's reaction, when `reactions` has one.
 */
export function registerEvents(
  app: App,
  seen: EventsSeen,
  reactions: ReadonlyMap<string, Reaction> = new Map(),
): void {
  for (const definition of SEEN_EVENTS) {
    const react = reactions.get(definition.type) as ((event: unknown, context: HandlerContext) => unknown) | undefined;
    // Every event is recorded as the library read it: the handler needs no field of its own.
    const anyEvent = definition as unknown as MessageDefinition<t.AnyJsonShape>;
    app.eventHandler(anyEvent, async (event, context) => {
      seen.add(definition.type, event);
      if (react !== undefined) {
        await react(event, context);
      }
    });
  }
}

export function eventRoutes(seen: EventsSeen): Route[] {
  return [
    route('GET', '/events/seen', (request) => {
      const params = queryParams(request);
      return seen.seen(params.get('type'), params.get('contains'));
    }),
  ];
}
