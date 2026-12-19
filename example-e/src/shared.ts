/**
 * The shared queries (contracts/messages.md, "Shared queries"), which all five services serve, and their caller side
 * (contracts/http.md, "Shared queries"):
 *
 * - `examples.Inventory` (a shared point query): `GET /inventory` sends it as a point query, `GET /scatter/inventory`
 *   as a scatter-gather to every live instance of every service;
 * - `examples.Rows` (a shared streaming query): `GET /stream/rows` streams it from one instance;
 * - `examples.WatchCounter` (a shared subscription query) on in-memory counters: `GET /subscribe/counter` subscribes,
 *   `POST /counters/{name}/increment` adds one to this instance's counter and emits it;
 * - `examples.OpenSubscriptions` (a shared point query): `GET /subscribe/open` gathers it.
 *
 * The scatter-gather, the list and the watch are written once (`gatherView`, `collectList`, `watch`), for these queries
 * and for the story's (`examples.OrderFacts`, the invoices' list and watch).
 */

import {
  type App,
  type GatherPart,
  HandlerError,
  type MessageDefinition,
  NoHandlerError,
  type t,
} from 'snodra-messaging';
import { ApiError, codeName, type Params, queryParams, type Route, route } from './http.js';
import {
  Counter,
  CounterChanged,
  Inventory,
  InventoryLevel,
  OpenSubscriptions,
  Row,
  Rows,
  SubscriptionCount,
  WatchCounter,
} from './messages.js';

/** example-e's fixed `InventoryLevel.count`. */
export const INVENTORY_COUNT = 4;
/** The deadline of a whole scatter-gather, in milliseconds. */
export const GATHER_DEADLINE_MS = 3000;
/** The stream's idle timeout: the hub ends it with `TIMEOUT` when no row arrives within it. */
export const STREAM_IDLE_TIMEOUT_MS = 5000;

type CounterValue = t.Infer<typeof Counter>;

/** What hands a counter's change to the subscriptions this instance serves: the library's `Updates`. */
export interface Emitter {
  emit(match: ((query: { name: string }) => boolean) | undefined, update: CounterValue): number;
}

/** This instance's side of the shared queries. */
export class Shared {
  private answered = 0;
  private readonly counters = new Map<string, number>();
  /** Reaches the open `WatchCounter` subscriptions (set by `registerShared`). */
  updates: Emitter | undefined;
  /** How many subscriptions this instance serves now (set by `registerShared`). */
  served: () => number = () => 0;

  constructor(
    readonly service: string,
    readonly instance: string,
  ) {}

  inventory(query: { readonly item: string }): t.Infer<typeof InventoryLevel> {
    this.answered += 1;
    return InventoryLevel({
      service: this.service,
      instance: this.instance,
      item: query.item,
      count: INVENTORY_COUNT,
      answered: this.answered,
    });
  }

  /**
   * The rows `1..count`, one at a time (each waits for the caller's credit). With `failAt > 0` it fails on reaching
   * that row: `HANDLER_ERROR` "Rows failed at row <n>".
   */
  async *rows(query: { readonly count: number; readonly failAt?: number }): AsyncGenerator<t.Infer<typeof Row>> {
    const failAt = query.failAt ?? 0;
    for (let n = 1; n <= query.count; n += 1) {
      if (failAt > 0 && n === failAt) {
        throw new HandlerError(`Rows failed at row ${n}`);
      }
      yield Row({ service: this.service, instance: this.instance, n });
    }
  }

  /** The initial result of a `WatchCounter` subscription: this instance's counter (0 for a name nobody incremented). */
  counterInitial(query: { readonly name: string }): CounterValue {
    return Counter({
      service: this.service,
      instance: this.instance,
      name: query.name,
      value: this.counters.get(query.name) ?? 0,
    });
  }

  /**
   * Adds one to this instance's counter `name` and emits the change to every subscription of that name it serves. It
   * runs without awaiting, so the increments of one counter are emitted in the order of their values.
   */
  increment(name: string): CounterValue {
    const value = (this.counters.get(name) ?? 0) + 1;
    this.counters.set(name, value);
    this.updates?.emit(
      (query) => query.name === name,
      CounterChanged({ service: this.service, instance: this.instance, name, value }),
    );
    return Counter({ service: this.service, instance: this.instance, name, value });
  }

  openSubscriptions(): t.Infer<typeof SubscriptionCount> {
    return SubscriptionCount({ service: this.service, instance: this.instance, open: this.served() });
  }
}

/** Registers the four shared queries' handlers, all four shared. */
export function registerShared(app: App, shared: Shared): void {
  app.queryHandler(Inventory, InventoryLevel, (query) => shared.inventory(query), { shared: true });
  app.streamingQueryHandler(Rows, Row, (query) => shared.rows(query), { shared: true });
  shared.updates = app.subscriptionQueryHandler(
    WatchCounter,
    { initial: Counter, update: CounterChanged },
    (query) => shared.counterInitial(query),
    { shared: true },
  );
  app.queryHandler(OpenSubscriptions, SubscriptionCount, () => shared.openSubscriptions(), { shared: true });
  shared.served = () => app.subscriptionsServed;
}

/**
 * `definition` read as any JSON: the views below keep what the library read without naming its fields, and a generic
 * definition's inferred value type is more than the compiler unfolds.
 */
function anyJson(definition: MessageDefinition): MessageDefinition<t.AnyJsonShape> {
  return definition as unknown as MessageDefinition<t.AnyJsonShape>;
}

/** One part of a scatter-gather's answer as the HTTP side shows it. */
export interface PartView {
  readonly service: string;
  readonly instance: string;
  readonly result: unknown;
  readonly error: { readonly code: string; readonly message: string } | null;
}

/**
 * A part of a scatter-gather's answer: what the hub says about the target, then its result as the handler wrote it or
 * its error. A part that failed at its target has the target's code; one whose answer could not be read has none.
 */
export function partView(part: GatherPart<unknown>): PartView {
  if (part.error === undefined) {
    return { service: part.service, instance: part.instance, result: part.value ?? null, error: null };
  }
  return {
    service: part.service,
    instance: part.instance,
    result: null,
    error: { code: codeName(part.error), message: part.error.message },
  };
}

/** What `gatherView` answers. */
export interface GatherView {
  readonly parts: readonly PartView[];
  readonly failed: number;
  readonly timedOut: number;
}

/**
 * `query` as a scatter-gather to every live instance of every service that serves it, within `GATHER_DEADLINE_MS`:
 * `{parts, failed, timedOut}`; a gather with no target at all is the hub's `NO_HANDLER`.
 */
export async function gatherView(
  app: App,
  type: string,
  query: unknown,
  reply: MessageDefinition,
  maxResults = 0,
): Promise<GatherView> {
  const gathered = await app.queries.scatterGather(query, anyJson(reply), { maxResults, timeoutMs: GATHER_DEADLINE_MS });
  if (gathered.targets === 0 && gathered.parts.length === 0) {
    throw new NoHandlerError(type, 'no instance serves it');
  }
  return {
    parts: gathered.parts.map((part) => partView(part as GatherPart<unknown>)),
    failed: gathered.failed,
    timedOut: gathered.timedOut,
  };
}

/** `examples.Inventory` for `item` as a scatter-gather: `GET /scatter/inventory`, and the built-in schedule. */
export function scatter(app: App, item: string, maxResults: number): Promise<GatherView> {
  return gatherView(app, Inventory.type, Inventory({ item }), InventoryLevel, maxResults);
}

/** What `collectRows` answers. */
export interface RowsView {
  readonly rows: readonly t.Infer<typeof Row>[];
  readonly count: number;
  readonly service: string | null;
}

/** Streams `examples.Rows` from one instance and collects it: `GET /stream/rows`, and the built-in schedule. */
export async function collectRows(
  app: App,
  count: number,
  credit: number,
  maxResults = 0,
  take = 0,
  failAt = 0,
): Promise<RowsView> {
  const rows: t.Infer<typeof Row>[] = [];
  const stream = app.queries.stream(Rows({ count, failAt }), Row, {
    initialCredit: credit,
    maxResults,
    timeoutMs: STREAM_IDLE_TIMEOUT_MS,
  });
  // Leaving the loop before the end (take) cancels the stream at the hub, which cancels the handler.
  for await (const row of stream) {
    rows.push(row);
    if (take > 0 && rows.length >= take) {
      break;
    }
  }
  return { rows, count: rows.length, service: rows[0]?.service ?? null };
}

/**
 * Streams `query` from one instance and collects the items, as the library writes them: `{items, count}`. `take`
 * above 0 stops after that many and cancels the stream (a normal end).
 */
export async function collectList(
  app: App,
  query: unknown,
  item: MessageDefinition,
  take: number,
  credit: number,
): Promise<{ items: unknown[]; count: number }> {
  const items: unknown[] = [];
  for await (const value of app.queries.stream(query, anyJson(item), {
    initialCredit: credit,
    timeoutMs: STREAM_IDLE_TIMEOUT_MS,
  })) {
    items.push(value);
    if (take > 0 && items.length >= take) {
      break;
    }
  }
  return { items, count: items.length };
}

/** What `watch` answers. */
export interface WatchView {
  readonly initial: unknown;
  readonly updates: unknown[];
  readonly complete: boolean;
}

/**
 * Subscribes to `query`, calls `opened` once the initial result is in (the subscription is open), collects up to
 * `wanted` updates within `waitMs`, and cancels the subscription in every case. `waitMs` is also the subscription's
 * timeout for the initial result.
 */
export async function watch(
  app: App,
  query: unknown,
  initial: MessageDefinition,
  update: MessageDefinition,
  wanted: number,
  waitMs: number,
  opened: () => unknown = () => undefined,
): Promise<WatchView> {
  const subscription = await app.queries.subscribe(query, anyJson(initial), anyJson(update), { timeoutMs: waitMs });
  const updates: unknown[] = [];
  try {
    const first = subscription.initial;
    opened();
    if (wanted > 0) {
      let timer: NodeJS.Timeout | undefined;
      const timedOut = new Promise<'timeout'>((resolve) => {
        timer = setTimeout(() => resolve('timeout'), waitMs);
      });
      try {
        while (updates.length < wanted) {
          const next = await Promise.race([subscription.next(), timedOut]);
          if (next === 'timeout' || next.done === true) {
            break; // the wait ran out, or the subscription ended cleanly: complete is false
          }
          updates.push(next.value);
        }
      } finally {
        clearTimeout(timer);
      }
    }
    return { initial: first, updates, complete: updates.length === wanted };
  } finally {
    subscription.cancel();
  }
}

/** The counter `name` watched (`watch`): `GET /subscribe/counter`, and the built-in schedule. */
export function watchCounter(
  app: App,
  name: string,
  wanted: number,
  waitMs: number,
  opened: () => unknown = () => undefined,
): Promise<WatchView> {
  return watch(app, WatchCounter({ name }), Counter, CounterChanged, wanted, waitMs, opened);
}

/**
 * The parameters of a watch, as `/subscribe/counter` reads them: how many updates (`updates`, default 1) and the wait
 * in milliseconds (`timeoutMs`, default 10 000).
 */
export function watchParams(params: Params): { wanted: number; waitMs: number } {
  return { wanted: params.integer('updates', 1, 0), waitMs: params.integer('timeoutMs', 10_000, 1) };
}

export function sharedRoutes(app: App, shared: Shared): Route[] {
  return [
    route('GET', '/inventory', (request) =>
      app.queries.send(Inventory({ item: queryParams(request).text('item', 'widget') }), InventoryLevel),
    ),
    route('GET', '/scatter/inventory', (request) => {
      const params = queryParams(request);
      return scatter(app, params.text('item', 'widget'), params.integer('maxResults', 0, 0));
    }),
    route('GET', '/stream/rows', (request) => {
      const params = queryParams(request);
      const count = params.integer('count', 10, 0);
      const credit = params.integer('credit', 64, 1);
      const maxResults = params.integer('maxResults', 0, 0);
      const take = params.integer('take', 0, 0);
      const failAt = params.integer('failAt', 0, 0);
      return collectRows(app, count, credit, maxResults, take, failAt);
    }),
    route('GET', '/subscribe/counter', (request) => {
      const params = queryParams(request);
      const name = params.text('name', undefined);
      const { wanted, waitMs } = watchParams(params);
      return watchCounter(app, name, wanted, waitMs);
    }),
    route('POST', '/counters/{name}/increment', (request) => {
      const name = request.params.name ?? '';
      if (name.trim() === '') {
        throw ApiError.badRequest('name must not be blank');
      }
      return shared.increment(name);
    }),
    route('GET', '/subscribe/open', async () => {
      // The subscriptions every instance serves now: one `SubscriptionCount` per instance that answered in time.
      const gathered = await app.queries.scatterGather(OpenSubscriptions({ scope: 'all' }), SubscriptionCount, {
        timeoutMs: GATHER_DEADLINE_MS,
      });
      return gathered.parts.filter((part) => part.error === undefined && part.value !== undefined).map((part) => part.value);
    }),
  ];
}
