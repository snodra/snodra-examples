// The HTTP side (contracts/http.md): the parameters, the request bodies, the error answers, the server and the
// partner webhook's verification.

import assert from 'node:assert/strict';
import { once } from 'node:events';
import test from 'node:test';
import {
  CancelledError,
  HandlerBusyError,
  HandlerDisconnectedError,
  InvalidRequestError,
  MessageTimeoutError,
  NeverSentError,
  NoHandlerError,
  OutcomeUnknownError,
  PermissionDeniedError,
  RemoteHandlerError,
  SnodraError,
  UnauthenticatedError,
  webhookHmacHex,
} from 'snodra-messaging';
import {
  ApiError,
  BodyFields,
  bodyValue,
  buildServer,
  jsonBody,
  Params,
  partnerRoutes,
  route,
  toApiError,
} from '../dist/http.js';
import { encoder } from './support.mjs';

const params = (query) => new Params(new URLSearchParams(query));

function badRequest(run) {
  assert.throws(run, (error) => error instanceof ApiError && error.status === 400 && error.code === 'BAD_REQUEST');
}

test('a text parameter takes its default and refuses blank', () => {
  assert.equal(params('').text('item', 'widget'), 'widget');
  assert.equal(params('item=bolt').text('item', 'widget'), 'bolt');
  badRequest(() => params('item=').text('item', 'widget'));
  badRequest(() => params('item=%20').text('item', 'widget'));
  badRequest(() => params('').text('item', undefined));
});

test('an integer parameter takes its default and refuses what is not a number or too small', () => {
  assert.equal(params('').integer('count', 10, 0), 10);
  assert.equal(params('count=0').integer('count', 10, 0), 0);
  assert.equal(params('count=7').integer('count', 10, 0), 7);
  for (const query of ['count=-1', 'count=x', 'count=', 'count=1.5', 'count=1e3']) {
    badRequest(() => params(query).integer('count', 10, 0));
  }
});

test('a body is a JSON object; a value is a JSON string that is not blank', () => {
  assert.deepEqual(jsonBody(encoder.encode('{"a": 1}'), 'a note'), { a: 1 });
  assert.equal(bodyValue(encoder.encode('{"value": "Ada"}')), 'Ada');
  for (const body of ['', 'not json', '[]', 'null', '3', '{}', '{"value": 3}', '{"value": null}', '{"value": "  "}']) {
    badRequest(() => bodyValue(encoder.encode(body)));
  }
  badRequest(() => jsonBody(new Uint8Array([0xff, 0xfe]), 'a note'));
});

test('a body integer is any integral JSON number within 32 bits; nothing is converted', () => {
  const fields = new BodyFields(encoder.encode('{"a": 3, "b": 3.0, "c": 3e0, "d": 2147483647, "s": "x"}'), 'a body');
  assert.deepEqual(['a', 'b', 'c', 'd'].map((name) => fields.integer(name, 1)), [3, 3, 3, 2147483647]);
  assert.equal(fields.text('s'), 'x');
  assert.ok(fields.has('a') && !fields.has('z'));
  for (const body of ['{"n": 3.5}', '{"n": "3"}', '{"n": true}', '{"n": null}', '{"n": 2147483648}', '{"n": 0}']) {
    badRequest(() => new BodyFields(encoder.encode(body), 'a body').integer('n', 1));
  }
  for (const body of ['{"s": 3}', '{"s": null}', '{"s": " "}', '{"s": ["x"]}']) {
    badRequest(() => new BodyFields(encoder.encode(body), 'a body').text('s'));
  }
});

const noHub = { hubIds: () => [] };
const oneHub = { hubIds: () => ['hub-1'] };

for (const [error, status, code] of [
  [new NoHandlerError('examples.Shout'), 503, 'NO_HANDLER'],
  [new MessageTimeoutError('examples.Shout'), 504, 'TIMEOUT'],
  [new HandlerDisconnectedError('examples.Shout'), 503, 'HANDLER_DISCONNECTED'],
  [new RemoteHandlerError('boom'), 502, 'HANDLER_ERROR'],
  [new UnauthenticatedError(), 502, 'UNAUTHENTICATED'],
  [new InvalidRequestError('bad'), 502, 'INVALID_REQUEST'],
  [new PermissionDeniedError(), 403, 'PERMISSION_DENIED'],
  [new HandlerBusyError('examples.Shout'), 503, 'RESOURCE_EXHAUSTED'],
  [new CancelledError(), 502, 'CANCELLED'],
  [new NeverSentError('no hub took it'), 503, 'UNAVAILABLE'],
  [new OutcomeUnknownError('lost'), 503, 'UNAVAILABLE'],
  [new SnodraError('a code of the library', { code: 'STORE_FAILED' }), 502, 'ERROR_CODE_UNSPECIFIED'],
  [Object.assign(new Error('late'), { name: 'TimeoutError' }), 504, 'TIMEOUT'],
  [new Error('what'), 502, 'ERROR_CODE_UNSPECIFIED'],
  [ApiError.notFound('no such order'), 404, 'NOT_FOUND'],
]) {
  test(`${error.constructor.name} ${code} answers ${status}`, () => {
    const api = toApiError(error, oneHub);
    assert.deepEqual([api.status, api.code], [status, code]);
  });
}

test('NO_HANDLER with no hub connection at all is the service\u2019s own UNAVAILABLE', () => {
  const api = toApiError(new NoHandlerError('examples.Shout'), noHub);
  assert.deepEqual([api.status, api.code], [503, 'UNAVAILABLE']);
});

/** A server on an ephemeral port for the test; closed after. */
async function serve(t, routes, hub) {
  const server = buildServer(routes, hub);
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise((resolve) => server.close(resolve)));
  return `http://127.0.0.1:${server.address().port}`;
}

test('the server answers the error bodies, an unknown path and an oversized body', async (t) => {
  const base = await serve(
    t,
    [
      route('GET', '/info', () => ({ service: 'example-e' })),
      route('GET', '/fails', () => {
        throw new RemoteHandlerError('Rows failed at row 3');
      }),
      route('GET', '/none', () => {
        throw new NoHandlerError('examples.Shout');
      }),
      route('GET', '/invalid', () => {
        throw new InvalidRequestError('the payload does not fit');
      }),
      route('GET', '/refuses', () => {
        throw ApiError.badRequest('item must not be blank');
      }),
      route('POST', '/echo/{id}', (request) => ({ id: request.params.id, value: bodyValue(request.body) })),
    ],
    oneHub,
  );

  const info = await fetch(`${base}/info`);
  assert.deepEqual([info.status, await info.json()], [200, { service: 'example-e' }]);
  assert.match(info.headers.get('content-type'), /application\/json/);

  const fails = await fetch(`${base}/fails`);
  assert.deepEqual([fails.status, await fails.json()], [502, { error: 'HANDLER_ERROR', message: 'Rows failed at row 3' }]);
  const none = await fetch(`${base}/none`);
  assert.deepEqual([none.status, (await none.json()).error], [503, 'NO_HANDLER']);
  const invalid = await fetch(`${base}/invalid`);
  assert.deepEqual([invalid.status, (await invalid.json()).error], [502, 'INVALID_REQUEST']);
  const refuses = await fetch(`${base}/refuses`);
  assert.deepEqual([refuses.status, (await refuses.json()).error], [400, 'BAD_REQUEST']);

  const echo = await fetch(`${base}/echo/a%20b`, { method: 'POST', body: '{"value": "Ada"}' });
  assert.deepEqual(await echo.json(), { id: 'a b', value: 'Ada' });
  const notJson = await fetch(`${base}/echo/x`, { method: 'POST', body: 'nope' });
  assert.deepEqual([notJson.status, (await notJson.json()).error], [400, 'BAD_REQUEST']);

  for (const [method, path] of [
    ['GET', '/nowhere'],
    ['POST', '/info'],
    ['GET', '/echo/x'],
  ]) {
    const unknown = await fetch(`${base}${path}`, { method });
    assert.deepEqual([unknown.status, (await unknown.json()).error], [404, 'NOT_FOUND'], `${method} ${path}`);
  }

  const large = await fetch(`${base}/echo/x`, { method: 'POST', body: 'x'.repeat((1 << 20) + 1) });
  assert.equal(large.status, 413);
  assert.equal(await large.text(), '');
});

test('the partner webhook verifies the raw body by either header before it is read, and answers no body', async (t) => {
  const secret = 'dev-only-partner-webhook-secret';
  const delivered = [];
  const base = await serve(
    t,
    partnerRoutes(secret, async (body) => {
      const text = new TextDecoder().decode(body);
      if (text === 'boom') throw new Error('the store is down');
      if (!text.startsWith('{')) return false;
      delivered.push(text);
      return true;
    }),
  );
  const body = '{"deliveryId": "d-1", "jobId": "inv-1", "name": "webhook-ada"}';
  const post = (headers, payload = body) =>
    fetch(`${base}/partner/webhook`, { method: 'POST', headers, body: payload });

  const bySecret = await post({ 'X-Snodra-Webhook-Secret': secret });
  assert.deepEqual([bySecret.status, await bySecret.text()], [200, '']);
  const bySignature = await post({ 'x-snodra-signature': `sha256=${webhookHmacHex(secret, encoder.encode(body))}` });
  assert.equal(bySignature.status, 200);
  assert.deepEqual(delivered, [body, body]);

  for (const headers of [
    {},
    { 'X-Snodra-Webhook-Secret': 'wrong' },
    { 'X-Snodra-Signature': webhookHmacHex(secret, encoder.encode(`${body} `)) },
  ]) {
    const refused = await post(headers);
    assert.deepEqual([refused.status, await refused.text()], [401, ''], JSON.stringify(headers));
  }
  assert.equal(delivered.length, 2);

  assert.equal((await post({ 'X-Snodra-Webhook-Secret': secret }, 'no notification')).status, 400);
  assert.equal((await post({ 'X-Snodra-Webhook-Secret': secret }, 'boom')).status, 500);
});

test('the partner webhook answers 501 while no delivery is wired, after the verification', async (t) => {
  const base = await serve(t, partnerRoutes('s3cret', undefined));
  const unverified = await fetch(`${base}/partner/webhook`, { method: 'POST', body: '{}' });
  assert.equal(unverified.status, 401);
  const verified = await fetch(`${base}/partner/webhook`, {
    method: 'POST',
    headers: { 'X-Snodra-Webhook-Secret': 's3cret' },
    body: '{}',
  });
  assert.equal(verified.status, 501);
});
