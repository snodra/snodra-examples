/**
 * The built-in schedule (contracts/http.md, "GET /schedule"): while it is on, once registered with a hub, this
 * instance runs a round after a wait drawn uniformly between the bounds (from a generator seeded with its instance's
 * host name), again and again. A round calls the same functions the HTTP endpoints call, in the contract's order, and
 * goes on after a failed step; it logs one line. The settings are in `settings.ts` (`ScheduleSettings`).
 */

import { randomBytes } from 'node:crypto';
import { setTimeout as sleep } from 'node:timers/promises';
import type { App } from 'snodra-messaging';
import { publishNote } from './audit.js';
import { orderFacts } from './facts.js';
import { ApiError, type Route, route, toApiError } from './http.js';
import { callGet, callIssue } from './invoices.js';
import { now } from './messages.js';
import type { RingCaller } from './ring.js';
import type { ScheduleSettings } from './settings.js';
import { collectRows, type Shared, scatter, watchCounter } from './shared.js';

/** How long `counter.subscribe` waits for the initial result, and then for the update of its own increment. */
export const SUBSCRIBE_TIMEOUT_MS = 5000;
/** How long one wait for the hub's confirmation of the registration lasts before the next. */
export const REGISTRATION_WAIT_MS = 5000;

/** The eleven steps of a round, in the contract's order. */
export const STEPS = [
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
] as const;

export type StepName = (typeof STEPS)[number];

/**
 * `work`, or `undefined` as soon as `signal` is aborted, whichever comes first: what waits on the library (`ready()`, a
 * round's calls) must not hold a shutdown back. The abandoned work runs on and its outcome is dropped.
 */
export function untilAborted<T>(work: Promise<T>, signal: AbortSignal): Promise<T | undefined> {
  if (signal.aborted) {
    work.catch(() => undefined);
    return Promise.resolve(undefined);
  }
  return new Promise<T | undefined>((resolve, reject) => {
    const onAbort = () => resolve(undefined);
    signal.addEventListener('abort', onAbort, { once: true });
    work.then(
      (value) => {
        signal.removeEventListener('abort', onAbort);
        resolve(value);
      },
      (error: unknown) => {
        signal.removeEventListener('abort', onAbort);
        if (signal.aborted) resolve(undefined);
        else reject(error);
      },
    );
  });
}

/**
 * A run: 6 lower-case hex characters from the OS random source, never from the schedule's generator (seeded by host
 * name, it would repeat after a restart).
 */
export function newRun(): string {
  return randomBytes(3).toString('hex');
}

/** The value `v` of round `r` of the run `run`: `<service>-<run>-r<r>`. */
export function roundValue(service: string, run: string, r: number): string {
  return `${service}-${run}-r${r}`;
}

/**
 * The toy command's value in round `r`, whose value is `v`: on the services with a partner saga for their toy
 * (example-a, example-b) the prefix makes the partner answer by webhook, by polling or on the topic in turn; elsewhere
 * `v` as it is.
 */
export function toyValue(service: string, v: string, r: number): string {
  if (service !== 'example-a' && service !== 'example-b') {
    return v;
  }
  return storyValue(v, r);
}

/**
 * The story's value in round `r`, whose value is `v`: the prefix makes the partner answer by webhook, by polling or on
 * the topic in turn, `v` as it is every fourth round.
 */
export function storyValue(v: string, r: number): string {
  switch (r % 4) {
    case 0:
      return `webhook-${v}`;
    case 1:
      return `poll-${v}`;
    case 2:
      return `topic-${v}`;
    default:
      return v;
  }
}

/** A generator of uniform numbers in [0, 1) seeded with `seed` (mulberry32 over an FNV-1a hash of the text). */
export function seededRandom(seed: string): () => number {
  let state = 0x811c9dc5;
  for (const char of seed) {
    state ^= char.codePointAt(0) as number;
    state = Math.imul(state, 0x01000193) >>> 0;
  }
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let x = state;
    x = Math.imul(x ^ (x >>> 15), x | 1);
    x ^= x + Math.imul(x ^ (x >>> 7), x | 61);
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

export interface StepResult {
  readonly step: StepName;
  readonly ok: boolean;
  readonly error: string | null;
}

export interface RoundResult {
  readonly round: number;
  readonly at: string;
  readonly outcome: 'ok' | 'failed';
  readonly steps: readonly StepResult[];
}

/** The schedule's settings, what it has done, and its rounds. */
export class Schedule {
  private rounds = 0;
  private last: RoundResult | null = null;
  /** This process's run: unique per start, so a round's values never repeat those of an earlier start. */
  private readonly run = newRun();

  constructor(
    readonly settings: ScheduleSettings,
    private readonly app: App,
    private readonly ring: RingCaller,
    private readonly shared: Shared,
  ) {}

  /** `GET /schedule`'s answer: the settings, the rounds run so far, and the last one (`null` before the first). */
  view(): Record<string, unknown> {
    return {
      enabled: this.settings.enabled,
      min: this.settings.minText,
      max: this.settings.maxText,
      rounds: this.rounds,
      last: this.last,
    };
  }

  /**
   * Runs the schedule until `signal` is aborted (the service stops): nothing when it is off; else, once a hub has
   * confirmed the registration, a round after each wait. A round in flight when the signal is aborted is dropped,
   * neither recorded nor logged.
   */
  async start(signal: AbortSignal): Promise<void> {
    if (!this.settings.enabled) {
      return;
    }
    try {
      while (!signal.aborted) {
        try {
          if (await untilAborted(this.app.ready(REGISTRATION_WAIT_MS), signal)) break;
        } catch {
          // A refusal of the registration: the library keeps trying; so does the schedule.
          await sleep(REGISTRATION_WAIT_MS, undefined, { signal });
        }
      }
      const generator = seededRandom(this.shared.instance);
      let r = 0;
      while (!signal.aborted) {
        const { minMs, maxMs } = this.settings;
        await sleep(minMs + generator() * (maxMs - minMs), undefined, { signal });
        r += 1;
        const result = await untilAborted(this.round(r), signal);
        if (result === undefined || signal.aborted) return;
        const failed = result.steps
          .filter((step) => !step.ok)
          .map((step) => step.step)
          .join(',');
        console.log(`schedule round=${r} outcome=${result.outcome} failed=${failed}`);
        this.rounds = r;
        this.last = result;
      }
    } catch (error) {
      if (!signal.aborted) throw error;
    }
  }

  /** Round `r`: every step in order, with `v` = `<service>-<run>-r<r>`. */
  async round(r: number): Promise<RoundResult> {
    const at = now();
    const service = this.shared.service;
    const v = roundValue(service, this.run, r);
    const invoiceId = `inv-${v}`;

    const subscribe = async (): Promise<void> => {
      const watched = await watchCounter(this.app, v, 1, SUBSCRIBE_TIMEOUT_MS, () => this.shared.increment(v));
      const own = watched.updates.some((update) => {
        const u = update as { service?: unknown; instance?: unknown };
        return u.service === service && u.instance === this.shared.instance;
      });
      if (!own) {
        throw new ApiError(504, 'TIMEOUT', `no update of its own increment within ${SUBSCRIBE_TIMEOUT_MS / 1000} s`);
      }
    };

    const calls: Record<StepName, () => Promise<unknown>> = {
      'story.command': () =>
        callIssue(this.app, {
          invoiceId,
          orderId: v,
          paymentId: `pay-${v}`,
          customer: storyValue(v, r),
          sku: 'widget',
          amount: 10,
        }),
      'story.query': async () => {
        if ((await callGet(this.app, invoiceId)).status === 'UNKNOWN') {
          throw ApiError.notFound(`no invoice ${invoiceId}`);
        }
      },
      'toy.command': () => this.ring.toyCommand(toyValue(service, v, r)),
      'toy.query': () => this.ring.toyQuery(v),
      'ring.command': () => this.ring.ringCommand(v),
      'ring.query': () => this.ring.ringQuery(v),
      'inventory.scatter': () => scatter(this.app, 'widget', 0),
      'facts.scatter': () => orderFacts(this.app, v),
      'rows.stream': () => collectRows(this.app, 20, 8),
      'counter.subscribe': subscribe,
      'audit.note': () => publishNote(this.app, v, r % 6 === 0 ? `fail-${v}` : v),
    };
    const steps: StepResult[] = [];
    for (const step of STEPS) {
      try {
        await calls[step]();
        steps.push({ step, ok: true, error: null });
      } catch (error) {
        const api = toApiError(error, this.app);
        steps.push({ step, ok: false, error: `${api.code}: ${api.message}` });
      }
    }
    return { round: r, at, outcome: steps.every((step) => step.ok) ? 'ok' : 'failed', steps };
  }
}

export function scheduleRoutes(schedule: Schedule): Route[] {
  return [route('GET', '/schedule', () => schedule.view())];
}
