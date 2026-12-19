package main

// The events of the default processor: the six toy events, every service's, so this instance sees its own rolls and,
// across the ring, everyone else's toys; and the nineteen story events (contracts/messages.md, "Plain event
// handlers"), two of which also set a flag of the order's payments. It keeps the last eventsKept in memory, newest
// last, for GET /events/seen?type=&contains= (contracts/http.md).

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"sync"

	snodra "github.com/snodra/snodra-messaging-go"
)

// eventsKept is how many events an instance keeps.
const eventsKept = 200

// SeenEvent is one event as GET /events/seen shows it: its wire type and its JSON payload.
type SeenEvent struct {
	Type    string          `json:"type"`
	Payload json.RawMessage `json:"payload"`
}

// EventsSeen is the events seen, newest last.
type EventsSeen struct {
	mu     sync.Mutex
	events []SeenEvent
}

func newEventsSeen() *EventsSeen {
	return &EventsSeen{}
}

func (s *EventsSeen) add(event snodra.Message) {
	payload, err := json.Marshal(event)
	if err != nil {
		payload = json.RawMessage("null")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.events = append(s.events, SeenEvent{Type: event.MessageType(), Payload: payload})
	if extra := len(s.events) - eventsKept; extra > 0 {
		s.events = append([]SeenEvent(nil), s.events[extra:]...)
	}
}

// seen is the events kept, of exactly typ when it is not empty, and with a string value anywhere in the payload that
// contains contains (case-sensitive) when it is not empty.
func (s *EventsSeen) seen(typ, contains string) []SeenEvent {
	s.mu.Lock()
	defer s.mu.Unlock()
	matched := []SeenEvent{}
	for _, e := range s.events {
		if typ != "" && e.Type != typ {
			continue
		}
		if contains != "" {
			var payload any
			if json.Unmarshal(e.Payload, &payload) != nil || !hasStringContaining(payload, contains) {
				continue
			}
		}
		matched = append(matched, e)
	}
	return matched
}

// hasStringContaining says whether any string value of v, at any depth, contains text.
func hasStringContaining(v any, text string) bool {
	switch v := v.(type) {
	case string:
		return strings.Contains(v, text)
	case []any:
		for _, item := range v {
			if hasStringContaining(item, text) {
				return true
			}
		}
	case map[string]any:
		for _, item := range v {
			if hasStringContaining(item, text) {
				return true
			}
		}
	}
	return false
}

// registerEvents registers the handlers of the default processor: the six toy events and the nineteen story events.
// Each records the event; orders.OrderCancelled and shipping.ShipmentDelivered then set the flag orderCancelled or
// settled of the order's payments.
func registerEvents(app *snodra.App, seen *EventsSeen, payments *Payments) error {
	return errors.Join(
		see[GreetingDelivered](app, seen, nil),
		see[TextShouted](app, seen, nil),
		see[TextReversed](app, seen, nil),
		see[DiceRolled](app, seen, nil),
		see[CoinFlipped](app, seen, nil),
		see[PalindromeChecked](app, seen, nil),

		see[OrderPlaced](app, seen, nil),
		see[OrderConfirmed](app, seen, nil),
		see(app, seen, func(e OrderCancelled) { payments.orderCancelled(e.OrderID) }),
		see[OrderCompleted](app, seen, nil),
		see[StockReserved](app, seen, nil),
		see[StockReleased](app, seen, nil),
		see[StockRestocked](app, seen, nil),
		see[StockLow](app, seen, nil),
		see[PaymentAuthorized](app, seen, nil),
		see[PaymentDeclined](app, seen, nil),
		see[PaymentCaptured](app, seen, nil),
		see[PaymentRefunded](app, seen, nil),
		see[ShipmentCreated](app, seen, nil),
		see[ShipmentDispatched](app, seen, nil),
		see(app, seen, func(e ShipmentDelivered) { payments.settled(e.OrderID) }),
		see[ShipmentCancelled](app, seen, nil),
		see[InvoiceIssued](app, seen, nil),
		see[InvoiceVoided](app, seen, nil),
		see[CreditNoteIssued](app, seen, nil),
	)
}

// see registers the handler of the event type E in the default processor: it records the event, then reacts to it
// when react is not nil.
func see[E snodra.Message](app *snodra.App, seen *EventsSeen, react func(E)) error {
	return snodra.EventHandler(app, func(_ context.Context, e E) error {
		seen.add(e)
		if react != nil {
			react(e)
		}
		return nil
	})
}

func (s *server) eventRoutes(mux *http.ServeMux) {
	mux.Handle("GET /events/seen", endpoint(func(r *http.Request) (int, any, error) {
		p, err := readParams(r)
		if err != nil {
			return 0, nil, err
		}
		return http.StatusOK, s.seen.seen(p.get("type"), p.get("contains")), nil
	}))
}
