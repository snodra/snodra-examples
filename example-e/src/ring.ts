/**
 * The ring and the toy (contracts/http.md, "The ring and the toy"): `POST /ring/command` and `GET /ring/query` send the
 * neighbour's toy through the hub; `POST /toy/command` and `GET /toy/query` send this service's own
 * (`examples.CheckPalindrome`, `examples.CountPalindromes`), which the library answers in-process by default (a
 * command, or a query not registered as shared, that this instance handles), and through a hub when it sends
 * everything through one, as in the sandbox (`SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB`); with one instance the reply is
 * this instance's.
 *
 * The other services' types are not this service's: they are sent by wire name, each a definition of its own whose
 * payload is any JSON (one field), and the reply is read as any JSON, the JSON the neighbour wrote. A sender declares
 * nothing to the hub, so these types have no schema to agree on. example-e's own toy has its definitions in
 * `messages.ts` and no wire-name definition.
 */

import { type App, type MessageDefinition, message, t } from 'snodra-messaging';
import { bodyValue, queryParams, type Route, route } from './http.js';
import { CheckPalindrome, CountPalindromes, Palindrome, PalindromeCount } from './messages.js';

/** The service whose toy this process owns (`palindrome.ts`). */
export const OWNER = 'example-e';

/** The toy of one service of the ring: its owner, the wire names of its command and query, and their one field. */
export interface Toy {
  readonly owner: string;
  readonly commandType: string;
  readonly queryType: string;
  readonly field: string;
}

/** The five toys, in ring order (example-a → example-b → example-c → example-d → example-e → example-a). */
export const RING: readonly Toy[] = [
  { owner: 'example-a', commandType: 'examples.SendGreeting', queryType: 'examples.CountGreetings', field: 'name' },
  { owner: 'example-b', commandType: 'examples.Shout', queryType: 'examples.Reverse', field: 'text' },
  { owner: 'example-c', commandType: 'examples.RollDice', queryType: 'examples.CountRolls', field: 'player' },
  { owner: 'example-d', commandType: 'examples.FlipCoin', queryType: 'examples.CountFlips', field: 'caller' },
  { owner: OWNER, commandType: 'examples.CheckPalindrome', queryType: 'examples.CountPalindromes', field: 'word' },
];

/** The toy owned by `owner`; an `Error` for a service outside the ring. */
export function toyOf(owner: string): Toy {
  const toy = RING.find((candidate) => candidate.owner === owner);
  if (toy === undefined) {
    throw new Error(`${owner} is not in the ring`);
  }
  return toy;
}

/** Any JSON: what a neighbour replies, read as it wrote it. */
export const RawReply = message('examples.RawReply', { shape: t.anyJson() });

/** The wire-name definitions of the toys of the four other services, by wire name. */
export const WIRE_MESSAGES: ReadonlyMap<string, MessageDefinition<t.AnyJsonShape>> = new Map(
  RING.filter((toy) => toy.owner !== OWNER)
    .flatMap((toy) => [toy.commandType, toy.queryType])
    .map((name) => [name, message(name, { shape: t.anyJson() })]),
);

function wire(name: string, field: string, value: string): unknown {
  const definition = WIRE_MESSAGES.get(name);
  if (definition === undefined) {
    throw new Error(`${name} is example-e's own: it has no wire-name definition`);
  }
  return definition({ [field]: value });
}

/** The command of another service's toy, `{<field>: value}`; an `Error` for example-e's own. */
export function wireCommand(toy: Toy, value: string): unknown {
  return wire(toy.commandType, toy.field, value);
}

/** The query of another service's toy, `{<field>: value}`; an `Error` for example-e's own. */
export function wireQuery(toy: Toy, value: string): unknown {
  return wire(toy.queryType, toy.field, value);
}

/** What the ring and toy endpoints answer: the owner of the type, the wire name sent, and the reply as received. */
export interface RingAnswer {
  readonly target: string;
  readonly type: string;
  readonly reply: unknown;
}

/**
 * The calls of the ring and toy endpoints: the neighbour's toy through the hub, and this service's own. The HTTP routes
 * and the built-in schedule call them. `neighbour` is another service of the ring (an `Error` for example-e itself).
 */
export class RingCaller {
  private readonly toy: Toy;

  constructor(
    private readonly app: App,
    private readonly service: string,
    neighbour: string,
  ) {
    if (neighbour === OWNER) {
      throw new Error(`${OWNER} is not its own neighbour`);
    }
    this.toy = toyOf(neighbour);
  }

  async ringCommand(value: string): Promise<RingAnswer> {
    const reply = await this.app.commands.send(wireCommand(this.toy, value), RawReply);
    return { target: this.toy.owner, type: this.toy.commandType, reply };
  }

  async ringQuery(value: string): Promise<RingAnswer> {
    const reply = await this.app.queries.send(wireQuery(this.toy, value), RawReply);
    return { target: this.toy.owner, type: this.toy.queryType, reply };
  }

  async toyCommand(value: string): Promise<RingAnswer> {
    const reply = await this.app.commands.send(CheckPalindrome({ word: value }), Palindrome);
    return { target: this.service, type: CheckPalindrome.type, reply };
  }

  async toyQuery(value: string): Promise<RingAnswer> {
    const reply = await this.app.queries.send(CountPalindromes({ word: value }), PalindromeCount);
    return { target: this.service, type: CountPalindromes.type, reply };
  }
}

/** The ring and toy routes. */
export function ringRoutes(caller: RingCaller): Route[] {
  return [
    route('POST', '/ring/command', (request) => caller.ringCommand(bodyValue(request.body))),
    route('GET', '/ring/query', (request) => caller.ringQuery(queryParams(request).text('value', undefined))),
    route('POST', '/toy/command', (request) => caller.toyCommand(bodyValue(request.body))),
    route('GET', '/toy/query', (request) => caller.toyQuery(queryParams(request).text('value', undefined))),
  ];
}
