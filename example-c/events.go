package main

// The five toy events, consumed by this service's default processor: every service's, so this instance sees its own
// rolls and, across the ring, everyone else's toys. It keeps the last eventsKept in memory, newest last, for
// GET /events/seen?type=&contains= (contracts/http.md).

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"sync"

	snodra "github.com/snodra/snodra-messaging-go"
)

// eventsKept is how many events an instance keeps.
const eventsKept = 200

// SeenEvent is one toy event as GET /events/seen shows it: its wire type and its JSON payload.
type SeenEvent struct {
	Type    string          `json:"type"`
	Payload json.RawMessage `json:"payload"`
}

// EventsSeen is the toy events seen, newest last.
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

// registerEvents registers the five handlers of the default processor.
func registerEvents(app *snodra.App, seen *EventsSeen) error {
	for _, register := range []func(*snodra.App, *EventsSeen) error{
		see[GreetingDelivered], see[TextShouted], see[TextReversed], see[DiceRolled], see[CoinFlipped],
	} {
		if err := register(app, seen); err != nil {
			return err
		}
	}
	return nil
}

// see registers the handler of the event type E in the default processor.
func see[E snodra.Message](app *snodra.App, seen *EventsSeen) error {
	return snodra.HandleEvent(app, func(_ context.Context, e E) error {
		seen.add(e)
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
