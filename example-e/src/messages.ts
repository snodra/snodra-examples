/**
 * The message types example-e handles, sends, publishes and consumes (contracts/messages.md).
 *
 * A reply, a stream item, a subscription's initial result and its updates have no wire name of their own: they are
 * declared with a documentation name only. Every type that more than one service declares carries its checked-in
 * schema as its override (`shared`): the five shared queries, the toy events, the story events and the audit note.
 * The palindrome toy is example-e's own, declared by no other service, so the library generates its documents.
 *
 * The neighbour's toy is sent by wire name and is not here: see `ring.ts`.
 */

import { type MessageDefinition, message, t } from 'snodra-messaging';

/** The time now as an `at` is written: RFC 3339 in UTC, with milliseconds and a trailing `Z`. */
export function now(): string {
  return new Date().toISOString();
}

/** Every override this service declares: the type's payload (or event) document and its response document. */
export const DECLARED = new Map<string, { readonly schema: string; readonly response: string | undefined }>();

/** The copy of `contracts/schemas/<file>` in this package. */
export function schemaFile(file: string): URL {
  return new URL(`../schemas/${file}`, import.meta.url);
}

/**
 * `message(name, …)` with the type's checked-in schema, `<name>.json`, and with `response` its `<name>.response.json`
 * (the reply, the stream item, or a subscription's initial result and update together).
 */
function shared<Shape extends t.Shape>(name: string, shape: Shape, response = false): MessageDefinition<Shape> {
  const schema = `${name}.json`;
  const responseFile = response ? `${name}.response.json` : undefined;
  DECLARED.set(name, { schema, response: responseFile });
  return message(name, {
    shape,
    schema: schemaFile(schema),
    ...(responseFile === undefined ? {} : { responseSchema: schemaFile(responseFile) }),
  });
}

// --- The palindrome toy, example-e's own ------------------------------------------------------------------------

export const CheckPalindrome = message('examples.CheckPalindrome', { shape: t.object({ word: t.string() }) });
export const Palindrome = message('examples.Palindrome', {
  shape: t.object({ word: t.string(), palindrome: t.boolean() }),
});
export const CountPalindromes = message('examples.CountPalindromes', { shape: t.object({ word: t.string() }) });
export const PalindromeCount = message('examples.PalindromeCount', {
  shape: t.object({ word: t.string(), count: t.integer() }),
});

// --- The six toy events, consumed in the default processor -----------------------------------------------------

export const GreetingDelivered = shared(
  'examples.GreetingDelivered',
  t.object({ id: t.string(), name: t.string(), at: t.string() }),
);
export const TextShouted = shared('examples.TextShouted', t.object({ text: t.string(), at: t.string() }));
export const TextReversed = shared('examples.TextReversed', t.object({ text: t.string(), at: t.string() }));
export const DiceRolled = shared(
  'examples.DiceRolled',
  t.object({ player: t.string(), value: t.integer(), at: t.string() }),
);
export const CoinFlipped = shared(
  'examples.CoinFlipped',
  t.object({ caller: t.string(), side: t.string(), at: t.string() }),
);
export const PalindromeChecked = shared(
  'examples.PalindromeChecked',
  t.object({ word: t.string(), palindrome: t.boolean(), at: t.string() }),
);

export const TOY_EVENTS: readonly MessageDefinition[] = [
  GreetingDelivered,
  TextShouted,
  TextReversed,
  DiceRolled,
  CoinFlipped,
  PalindromeChecked,
];

// --- The shared queries, served by all five services -----------------------------------------------------------

export const Inventory = shared('examples.Inventory', t.object({ item: t.string() }), true);
export const InventoryLevel = message('examples.InventoryLevel', {
  shape: t.object({
    service: t.string(),
    instance: t.string(),
    item: t.string(),
    count: t.integer(),
    answered: t.integer(),
  }),
});

export const Rows = shared('examples.Rows', t.object({ count: t.integer(), failAt: t.optional(t.integer()) }), true);
export const Row = message('examples.Row', {
  shape: t.object({ service: t.string(), instance: t.string(), n: t.integer() }),
});

export const WatchCounter = shared('examples.WatchCounter', t.object({ name: t.string() }), true);
const counterShape = t.object({ service: t.string(), instance: t.string(), name: t.string(), value: t.integer() });
export const Counter = message('examples.Counter', { shape: counterShape });
export const CounterChanged = message('examples.CounterChanged', { shape: counterShape });

export const OpenSubscriptions = shared(
  'examples.OpenSubscriptions',
  t.object({ scope: t.optional(t.string()) }),
  true,
);
export const SubscriptionCount = message('examples.SubscriptionCount', {
  shape: t.object({ service: t.string(), instance: t.string(), open: t.integer() }),
});

export const OrderFacts = shared('examples.OrderFacts', t.object({ orderId: t.string() }), true);
export const OrderFactsAnswer = message('examples.OrderFactsAnswer', {
  shape: t.object({
    service: t.string(),
    instance: t.string(),
    orderId: t.string(),
    status: t.string(),
    facts: t.array(t.object({ type: t.string(), at: t.string() })),
  }),
});

// --- The audit note, consumed in the audit processor -----------------------------------------------------------

export const AuditNote = shared('examples.AuditNote', t.object({ key: t.string(), text: t.string(), at: t.string() }));

// --- The nineteen story events, consumed in the default processor ----------------------------------------------

export const OrderPlaced = shared(
  'orders.OrderPlaced',
  t.object({
    orderId: t.string(),
    customer: t.string(),
    sku: t.string(),
    quantity: t.integer(),
    amount: t.integer(),
    at: t.string(),
  }),
);
export const OrderConfirmed = shared('orders.OrderConfirmed', t.object({ orderId: t.string(), at: t.string() }));
export const OrderCancelled = shared(
  'orders.OrderCancelled',
  t.object({ orderId: t.string(), reason: t.string(), detail: t.string(), at: t.string() }),
);
export const OrderCompleted = shared('orders.OrderCompleted', t.object({ orderId: t.string(), at: t.string() }));

export const StockReserved = shared(
  'stock.StockReserved',
  t.object({ orderId: t.string(), sku: t.string(), quantity: t.integer(), level: t.integer(), at: t.string() }),
);
export const StockReleased = shared(
  'stock.StockReleased',
  t.object({ orderId: t.string(), sku: t.string(), quantity: t.integer(), level: t.integer(), at: t.string() }),
);
export const StockRestocked = shared(
  'stock.StockRestocked',
  t.object({ sku: t.string(), quantity: t.integer(), level: t.integer(), at: t.string() }),
);
export const StockLow = shared(
  'stock.StockLow',
  t.object({ sku: t.string(), level: t.integer(), restockId: t.string(), at: t.string() }),
);

const paymentAmount = t.object({ paymentId: t.string(), orderId: t.string(), amount: t.integer(), at: t.string() });
export const PaymentAuthorized = shared('payments.PaymentAuthorized', paymentAmount);
export const PaymentDeclined = shared(
  'payments.PaymentDeclined',
  t.object({ paymentId: t.string(), orderId: t.string(), reason: t.string(), at: t.string() }),
);
export const PaymentCaptured = shared('payments.PaymentCaptured', paymentAmount);
export const PaymentRefunded = shared('payments.PaymentRefunded', paymentAmount);

export const ShipmentCreated = shared(
  'shipping.ShipmentCreated',
  t.object({ shipmentId: t.string(), orderId: t.string(), customer: t.string(), at: t.string() }),
);
export const ShipmentDispatched = shared(
  'shipping.ShipmentDispatched',
  t.object({ shipmentId: t.string(), orderId: t.string(), at: t.string() }),
);
export const ShipmentDelivered = shared(
  'shipping.ShipmentDelivered',
  t.object({ shipmentId: t.string(), orderId: t.string(), at: t.string() }),
);
export const ShipmentCancelled = shared(
  'shipping.ShipmentCancelled',
  t.object({ shipmentId: t.string(), orderId: t.string(), reason: t.string(), at: t.string() }),
);

export const InvoiceIssued = shared(
  'billing.InvoiceIssued',
  t.object({
    invoiceId: t.string(),
    orderId: t.string(),
    customer: t.string(),
    sku: t.string(),
    amount: t.integer(),
    number: t.string(),
    at: t.string(),
  }),
);
export const InvoiceVoided = shared(
  'billing.InvoiceVoided',
  t.object({ invoiceId: t.string(), orderId: t.string(), reason: t.string(), at: t.string() }),
);
export const CreditNoteIssued = shared(
  'billing.CreditNoteIssued',
  t.object({
    creditNoteId: t.string(),
    invoiceId: t.string(),
    orderId: t.string(),
    amount: t.integer(),
    reason: t.string(),
    at: t.string(),
  }),
);

export const STORY_EVENTS: readonly MessageDefinition[] = [
  OrderPlaced,
  OrderConfirmed,
  OrderCancelled,
  OrderCompleted,
  StockReserved,
  StockReleased,
  StockRestocked,
  StockLow,
  PaymentAuthorized,
  PaymentDeclined,
  PaymentCaptured,
  PaymentRefunded,
  ShipmentCreated,
  ShipmentDispatched,
  ShipmentDelivered,
  ShipmentCancelled,
  InvoiceIssued,
  InvoiceVoided,
  CreditNoteIssued,
];
