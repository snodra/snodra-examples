/**
 * The HTTP side (contracts/http.md): what every route shares, the server on `node:http`, the parameters and the
 * error answers.
 *
 * Every error answer is `{error, message}`: `BAD_REQUEST` (400) and `NOT_FOUND` (404) are the service's own; a
 * request through the hub that fails answers the hub's error code name with its status, `UNAVAILABLE` (503) when no
 * hub took it or the service holds no hub connection (`toApiError`). The routes read their parameters and bodies
 * themselves (`Params`, `BodyFields`, `bodyValue`), so a refused one is always the contract's 400.
 */

import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { SnodraError, verifyWebhook } from 'snodra-messaging';

/** An error answer: its status, its error code and its message (for people). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }

  static badRequest(message: string): ApiError {
    return new ApiError(400, 'BAD_REQUEST', message);
  }

  static notFound(message: string): ApiError {
    return new ApiError(404, 'NOT_FOUND', message);
  }

  static unavailable(message: string): ApiError {
    return new ApiError(503, 'UNAVAILABLE', message);
  }
}

/** The status of each hub error code (contracts/http.md, "Errors"). */
export const STATUS: Readonly<Record<string, number>> = {
  NO_HANDLER: 503,
  TIMEOUT: 504,
  HANDLER_DISCONNECTED: 503,
  HANDLER_ERROR: 502,
  UNAUTHENTICATED: 502,
  INVALID_REQUEST: 502,
  PERMISSION_DENIED: 403,
  RESOURCE_EXHAUSTED: 503,
  CANCELLED: 502,
};

/** The library's codes of a request no hub took, or whose hub stream was lost: the service's own `UNAVAILABLE`. */
const UNAVAILABLE_CODES = new Set(['NEVER_SENT', 'OUTCOME_UNKNOWN']);

/** What tells whether this instance holds a hub connection: `App.hubIds()`. */
export interface HubLink {
  hubIds(): readonly string[];
}

/**
 * How `error` is answered. The service's own errors keep theirs. A failed request through the hub answers the code of
 * the hub's or the handler's error; a request no hub took (`NeverSentError`), one whose hub stream was lost
 * (`OutcomeUnknownError`), and a `NO_HANDLER` while the instance holds no hub connection at all are the service's own
 * `UNAVAILABLE`; a local abort by timeout is `TIMEOUT`; anything else has no code.
 */
export function toApiError(error: unknown, hub?: HubLink): ApiError {
  if (error instanceof ApiError) {
    return error;
  }
  const message = error instanceof Error ? error.message || error.name : String(error);
  if (error instanceof SnodraError) {
    if (UNAVAILABLE_CODES.has(error.code)) {
      return ApiError.unavailable(message);
    }
    if (error.code === 'NO_HANDLER' && hub !== undefined && hub.hubIds().length === 0) {
      return ApiError.unavailable(`no hub connection: ${message}`);
    }
    const status = STATUS[error.code];
    if (status !== undefined) {
      return new ApiError(status, error.code, message);
    }
    return new ApiError(502, 'ERROR_CODE_UNSPECIFIED', message);
  }
  if (error instanceof Error && (error.name === 'TimeoutError' || error.name === 'AbortError')) {
    return new ApiError(504, 'TIMEOUT', message);
  }
  return new ApiError(502, 'ERROR_CODE_UNSPECIFIED', message);
}

/** The code name of a gathered part's error: the hub's or the handler's code, `ERROR_CODE_UNSPECIFIED` otherwise. */
export function codeName(error: unknown): string {
  if (error instanceof SnodraError && STATUS[error.code] !== undefined) {
    return error.code;
  }
  return 'ERROR_CODE_UNSPECIFIED';
}

/** A request's query parameters. */
export class Params {
  constructor(private readonly query: URLSearchParams) {}

  /** The value of `name`, `undefined` when it is absent or empty. */
  get(name: string): string | undefined {
    const value = this.query.get(name);
    return value === null || value === '' ? undefined : value;
  }

  /** `name` as a string that is not blank; `fallback` when it is absent (`undefined`: it is required). */
  text(name: string, fallback: string | undefined): string {
    const value = this.query.get(name);
    if (value === null) {
      if (fallback === undefined) {
        throw ApiError.badRequest(`${name} is required`);
      }
      return fallback;
    }
    if (value.trim() === '') {
      throw ApiError.badRequest(`${name} must not be blank`);
    }
    return value;
  }

  /** `name` as an integer of at least `minimum`; `fallback` when it is absent. */
  integer(name: string, fallback: number, minimum: number): number {
    const value = this.query.get(name);
    if (value === null) {
      return fallback;
    }
    const text = value.trim();
    if (!/^[+-]?[0-9]+$/.test(text)) {
      throw ApiError.badRequest(`${name} must be a number`);
    }
    const number = Number(text);
    if (!Number.isSafeInteger(number)) {
      throw ApiError.badRequest(`${name} is too large`);
    }
    if (number < minimum) {
      throw ApiError.badRequest(`${name} must be at least ${minimum}`);
    }
    return number;
  }
}

/** The query parameters of `request`. */
export function queryParams(request: Request): Params {
  return new Params(request.url.searchParams);
}

/** The request body as a JSON object; anything else is a 400. */
export function jsonBody(body: Uint8Array, what: string): Record<string, unknown> {
  let value: unknown;
  try {
    value = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(body));
  } catch (error) {
    throw ApiError.badRequest(`the body is not ${what}: ${error instanceof Error ? error.message : String(error)}`);
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw ApiError.badRequest(`the body is not ${what}: a JSON object is wanted`);
  }
  return value as Record<string, unknown>;
}

/** 2**31: the first integer beyond a 32-bit signed one, the bound of every integer body field. */
const BEYOND_INT32 = 2 ** 31;

/**
 * The fields of a request body that is a JSON object. Each field has the JSON type its endpoint names: a string given
 * as a number, boolean, object, array or `null` is a 400. An integer is any JSON number with an integral value (`3`,
 * `3.0`, `3e0`) within a 32-bit signed integer; anything else is a 400. Nothing is converted from one JSON type into
 * another (contracts/http.md).
 */
export class BodyFields {
  private readonly fields: Record<string, unknown>;

  constructor(body: Uint8Array, what: string) {
    this.fields = jsonBody(body, what);
  }

  /** Whether the body names `name` (with any value, `null` included). */
  has(name: string): boolean {
    return Object.hasOwn(this.fields, name);
  }

  /** `name`, a JSON string that is not blank. */
  text(name: string): string {
    const value = this.fields[name];
    if (typeof value !== 'string') {
      throw ApiError.badRequest(`${name} must be a JSON string`);
    }
    if (value.trim() === '') {
      throw ApiError.badRequest(`${name} must not be blank`);
    }
    return value;
  }

  /** `name`, a JSON number with an integral value of at least `minimum`, within a 32-bit signed integer. */
  integer(name: string, minimum: number): number {
    const value = this.fields[name];
    if (typeof value !== 'number' || !Number.isInteger(value)) {
      throw ApiError.badRequest(`${name} must be a JSON integer`);
    }
    if (value < -BEYOND_INT32 || value >= BEYOND_INT32) {
      throw ApiError.badRequest(`${name} is too large`);
    }
    if (value < minimum) {
      throw ApiError.badRequest(`${name} must be at least ${minimum}`);
    }
    return value;
  }
}

/** The value of a request body `{"value": "..."}`: a JSON string that is not blank. */
export function bodyValue(body: Uint8Array): string {
  const value = jsonBody(body, 'a JSON object').value;
  if (typeof value !== 'string') {
    throw ApiError.badRequest('value must be a JSON string');
  }
  if (value.trim() === '') {
    throw ApiError.badRequest('value must not be blank');
  }
  return value;
}

/** An id of the path, a 400 when it is blank. */
export function pathId(value: string, name: string): string {
  if (value.trim() === '') {
    throw ApiError.badRequest(`${name} must not be blank`);
  }
  return value;
}

// --- The server ------------------------------------------------------------------------------------------------

/** What a route sees of a request: its method, its URL, its path parameters, its headers and its raw body. */
export interface Request {
  readonly method: string;
  readonly url: URL;
  readonly params: Readonly<Record<string, string>>;
  readonly headers: IncomingMessage['headers'];
  readonly body: Uint8Array;
}

/** What a route answers: a status and a JSON body, or no body at all (`body` undefined). */
export interface Answer {
  readonly status: number;
  readonly body?: unknown;
}

/** A route's answer: an `Answer`, or a plain value answered as a 200 with that JSON body. */
export type Handler = (request: Request) => Promise<Answer | unknown> | Answer | unknown;

/** One route: a method, a path pattern whose `{name}` segments are parameters, and its handler. */
export interface Route {
  readonly method: string;
  readonly path: string;
  readonly handler: Handler;
}

// An answer is marked, so a route's plain value that happens to have a `status` field is never read as one.
const ANSWER = Symbol('answer');

function isAnswer(value: unknown): value is Answer {
  return value !== null && typeof value === 'object' && (value as Record<symbol, unknown>)[ANSWER] === true;
}

function answer(status: number, body?: unknown): Answer {
  const value: Answer = body === undefined ? { status } : { status, body };
  Object.defineProperty(value, ANSWER, { value: true });
  return value;
}

/** An answer with a status and a JSON body: `json(202, note)`. */
export function json(status: number, body: unknown): Answer {
  return answer(status, body);
}

/** An answer with no body: `empty(200)`. */
export function empty(status: number): Answer {
  return answer(status);
}

export function route(method: string, path: string, handler: Handler): Route {
  return { method, path, handler };
}

/** Matches `path` against a pattern; the parameters (decoded) or `undefined`. */
function match(pattern: string, path: string): Record<string, string> | undefined {
  const want = pattern.split('/');
  const have = path.split('/');
  if (want.length !== have.length) {
    return undefined;
  }
  const params: Record<string, string> = {};
  for (let i = 0; i < want.length; i += 1) {
    const segment = want[i] as string;
    const given = have[i] as string;
    if (segment.startsWith('{') && segment.endsWith('}')) {
      try {
        params[segment.slice(1, -1)] = decodeURIComponent(given);
      } catch {
        return undefined;
      }
    } else if (segment !== given) {
      return undefined;
    }
  }
  return params;
}

/** The most of a request body this service reads; a larger one is refused with 413 (no body). */
export const MAX_BODY = 1 << 20;

class TooLarge extends Error {}

function readBody(request: IncomingMessage): Promise<Uint8Array> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    let size = 0;
    let over = false;
    request.on('data', (chunk: Buffer) => {
      size += chunk.length;
      if (size > MAX_BODY) {
        over = true;
        chunks.length = 0;
        return;
      }
      if (!over) chunks.push(chunk);
    });
    request.on('end', () => (over ? reject(new TooLarge()) : resolve(new Uint8Array(Buffer.concat(chunks)))));
    request.on('error', reject);
  });
}

function write(response: ServerResponse, value: Answer): void {
  if (value.body === undefined) {
    response.writeHead(value.status, { 'content-length': '0' });
    response.end();
    return;
  }
  const text = JSON.stringify(value.body);
  response.writeHead(value.status, {
    'content-type': 'application/json',
    'content-length': Buffer.byteLength(text),
  });
  response.end(text);
}

// --- The partner's webhook -------------------------------------------------------------------------------------

/**
 * Hands one verified webhook body to the library's ingress: `false` when the body is no notification (a 400); a throw
 * is any other failure (a 500, the partner retries).
 */
export type WebhookDelivery = (body: Uint8Array) => Promise<boolean>;

/**
 * `POST /partner/webhook` (contracts/http.md, "Partner sagas"): the partner's webhook. The whole raw body is verified
 * against the shared secret (`X-Snodra-Webhook-Secret`, or the `X-Snodra-Signature` HMAC) before it is read, then it
 * goes to `deliver`. No body in the answers: 200 for a new and a repeated delivery, 401 for a missing or wrong secret
 * or signature, 400 for a body that is no notification, 413 for a body over `MAX_BODY` (the server refuses it before
 * any route), 500 for any other failure (the partner retries), and 501 while no delivery is wired.
 */
export function partnerRoutes(secret: string, deliver: WebhookDelivery | undefined): Route[] {
  return [
    route('POST', '/partner/webhook', async (request) => {
      if (!verifyWebhook(secret, undefined, request.headers, request.body)) {
        return empty(401);
      }
      if (deliver === undefined) {
        return empty(501);
      }
      try {
        return empty((await deliver(request.body)) ? 200 : 400);
      } catch (error) {
        console.warn('a partner webhook delivery failed; the partner will retry:', error);
        return empty(500);
      }
    }),
  ];
}

/** An error as its answer; a 5xx is logged. */
export function answerError(error: unknown, hub?: HubLink): Answer {
  const api = toApiError(error, hub);
  if (api.status >= 500) {
    console.warn(`request failed: ${api.code} ${api.message}`);
  }
  return answer(api.status, { error: api.code, message: api.message });
}

/**
 * Answers one request: the first route of the method and path, an error raised by it answered as an error body
 * (`answerError`), an unknown path or method as `NOT_FOUND`.
 */
export async function dispatch(
  routes: readonly Route[],
  hub: HubLink | undefined,
  method: string,
  url: URL,
  headers: IncomingMessage['headers'],
  body: Uint8Array,
): Promise<Answer> {
  for (const candidate of routes) {
    if (candidate.method !== method) continue;
    const params = match(candidate.path, url.pathname);
    if (params === undefined) continue;
    try {
      const value = await candidate.handler({ method, url, params, headers, body });
      return isAnswer(value) ? value : answer(200, value);
    } catch (error) {
      return answerError(error, hub);
    }
  }
  return answer(404, { error: 'NOT_FOUND', message: `no route ${method} ${url.pathname}` });
}

/** The HTTP server of `routes` (not yet listening); `hub` tells `UNAVAILABLE` from `NO_HANDLER`. */
export function buildServer(routes: readonly Route[], hub?: HubLink): Server {
  return createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    readBody(request)
      .then((body) => dispatch(routes, hub, request.method ?? 'GET', url, request.headers, body))
      .catch((error: unknown) => (error instanceof TooLarge ? answer(413) : answerError(error, hub)))
      .then((value) => write(response, value))
      .catch((error: unknown) => {
        console.error('writing an answer failed:', error);
        response.destroy();
      });
  });
}
