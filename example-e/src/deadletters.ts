/**
 * The administration of the dead letters (contracts/http.md, "Audit": `/audit/dead-letters/**`), through the library.
 *
 * The library keeps the letters in the message store and administers them in the instance that runs their processor
 * (`app.deadLetters`): the same code the hub's processor controls run. These endpoints call it directly, so they need
 * no hub, no hub write token and no HTTP round trip; a foreign processor is refused before the library is asked.
 *
 * The answers are the contract's: a retry is always a 200 with its result (an unknown letter is `NotFound`), a discard
 * of an unknown letter is a 404 `NOT_FOUND`, and an unknown processor is a 400.
 */

import {
  ConfigurationError,
  type DeadLetter,
  InvalidRequestError,
  type RetryAllResult,
  type RetryResult,
} from 'snodra-messaging';
import { AUDIT_PROCESSOR } from './audit.js';
import { ApiError, empty, queryParams, type Route, route } from './http.js';

/** This service's event processors: the toy and story events' `default` and the audit notes' `audit`. */
export const PROCESSORS = ['default', AUDIT_PROCESSOR] as const;

/** The part of the library's `DeadLetterAdmin` this service uses. */
export interface LetterAdmin {
  list(processor?: string, limit?: number): Promise<readonly DeadLetter[]>;
  count(processor?: string): Promise<number>;
  retry(id: string): Promise<RetryResult>;
  retryAll(processor: string): Promise<RetryAllResult>;
  discard(id: string): Promise<boolean>;
}

/** A letter as `GET /audit/dead-letters` shows it. */
export function letterView(letter: DeadLetter): Record<string, unknown> {
  return {
    id: letter.id,
    processor: letter.processor,
    key: letter.key ?? null,
    eventType: letter.eventType ?? null,
    reason: letter.reason,
    attempts: letter.attempts,
    error: `${letter.error.type}: ${letter.error.message}`,
    blockedBy: letter.blockedBy ?? null,
  };
}

/** `processor` when it is one of this service's; none is every processor. */
function known(processor: string | undefined): string | undefined {
  if (processor === undefined || (PROCESSORS as readonly string[]).includes(processor)) {
    return processor;
  }
  throw ApiError.badRequest(`${processor} is not a processor of this service (${PROCESSORS.join(', ')})`);
}

/** The processor of the letter id (`<processor>:<source>:<segment>:<position>`), when it is one of this service's. */
function processorOf(id: string): string | undefined {
  const at = id.indexOf(':');
  if (at < 0) return undefined;
  const processor = id.slice(0, at);
  return (PROCESSORS as readonly string[]).includes(processor) ? processor : undefined;
}

/**
 * A library refusal as this service's answer: an instance that keeps no letters (another dead-letter mode, no store) or
 * that is not running yet is `UNAVAILABLE`, and anything else is returned as it is.
 */
function libraryFailure(error: unknown): unknown {
  if (error instanceof ConfigurationError || error instanceof InvalidRequestError) {
    return ApiError.unavailable(error.message);
  }
  return error;
}

/** Administers the dead letters through the library's administration of one instance. */
export class DeadLetterControl {
  constructor(private readonly letters: LetterAdmin) {}

  /** The letters of `processor` (every processor's when it is undefined), oldest first, at most `limit`. */
  async list(processor: string | undefined, limit: number): Promise<Record<string, unknown>[]> {
    const which = known(processor);
    try {
      return (await this.letters.list(which, limit)).map(letterView);
    } catch (error) {
      throw libraryFailure(error);
    }
  }

  /** How many letters `processor` has (every processor of the service when it is undefined). */
  async count(processor: string | undefined): Promise<number> {
    const which = known(processor);
    try {
      return await this.letters.count(which);
    } catch (error) {
      throw libraryFailure(error);
    }
  }

  /** Retries the letter once. Whatever the retry did is its result, always a 200. */
  async retry(id: string): Promise<{ result: string; detail: string | null }> {
    if (processorOf(id) === undefined) {
      return { result: 'NotFound', detail: null };
    }
    try {
      const outcome = await this.letters.retry(id);
      return { result: outcome.result, detail: outcome.detail === '' ? null : outcome.detail };
    } catch (error) {
      throw libraryFailure(error);
    }
  }

  /** Retries every letter of `processor`, key by key in order. */
  async retryAll(processor: string): Promise<RetryAllResult> {
    const which = known(processor) as string;
    try {
      const outcome = await this.letters.retryAll(which);
      return { retried: outcome.retried, failed: outcome.failed, blocked: outcome.blocked, skipped: outcome.skipped };
    } catch (error) {
      throw libraryFailure(error);
    }
  }

  /** Discards the letter: `false` when there is no such letter. */
  async discard(id: string): Promise<boolean> {
    if (processorOf(id) === undefined) {
      return false;
    }
    try {
      return await this.letters.discard(id);
    } catch (error) {
      throw libraryFailure(error);
    }
  }
}

export function deadLetterRoutes(control: DeadLetterControl): Route[] {
  return [
    route('GET', '/audit/dead-letters', (request) => {
      const params = queryParams(request);
      const limit = params.integer('limit', 100, 1);
      return control.list(params.get('processor'), limit);
    }),
    route('GET', '/audit/dead-letters/count', async (request) => ({
      count: await control.count(queryParams(request).get('processor')),
    })),
    route('POST', '/audit/dead-letters/retry-all', (request) =>
      control.retryAll(queryParams(request).get('processor') ?? AUDIT_PROCESSOR),
    ),
    // Always a 200 with the result, an unknown letter included (`NotFound`).
    route('POST', '/audit/dead-letters/{id}/retry', (request) => control.retry(request.params.id ?? '')),
    // A 200 with no body; 404 `NOT_FOUND` when there is no such letter.
    route('DELETE', '/audit/dead-letters/{id}', async (request) => {
      const id = request.params.id ?? '';
      if (!(await control.discard(id))) {
        throw ApiError.notFound(`no dead letter ${id}`);
      }
      return empty(200);
    }),
  ];
}
