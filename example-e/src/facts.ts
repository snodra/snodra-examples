/**
 * The order facts (contracts/messages.md, examples.OrderFacts; contracts/http.md, GET /scatter/order-facts): the
 * shared query every service serves, and the scatter-gather that asks every instance of every service.
 *
 * This instance answers what it knows of the order. Until the invoices are in (they own the status and the facts),
 * it knows nothing: `status` `UNKNOWN` and no facts.
 */

import type { App, t } from 'snodra-messaging';
import { queryParams, type Route, route } from './http.js';
import { OrderFacts, OrderFactsAnswer } from './messages.js';
import { type GatherView, gatherView } from './shared.js';

type Answer = t.Infer<typeof OrderFactsAnswer>;

/** The handler's answer for this instance: what it knows of the order. */
export function orderFactsOf(service: string, instance: string, orderId: string): Answer {
  return OrderFactsAnswer({ service, instance, orderId, status: 'UNKNOWN', facts: [] });
}

/** Registers the shared query's handler. */
export function registerFacts(app: App, service: string, instance: string): void {
  app.queryHandler(OrderFacts, OrderFactsAnswer, (query) => orderFactsOf(service, instance, query.orderId), {
    shared: true,
  });
}

/**
 * Asks every live instance of every service what it knows of the order, within the gather's 3 seconds:
 * `GET /scatter/order-facts`, and the built-in schedule.
 */
export function orderFacts(app: App, orderId: string): Promise<GatherView> {
  return gatherView(app, OrderFacts.type, OrderFacts({ orderId }), OrderFactsAnswer);
}

export function factsRoutes(app: App): Route[] {
  // A missing or blank `orderId` is a 400.
  return [
    route('GET', '/scatter/order-facts', (request) =>
      orderFacts(app, queryParams(request).text('orderId', undefined)),
    ),
  ];
}
