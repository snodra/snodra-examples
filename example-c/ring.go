package main

// The ring and the toy (contracts/http.md, "The ring and the toy"): POST /ring/command and GET /ring/query send the
// neighbour's toy through the hub; POST /toy/command and GET /toy/query send this service's own (examples.RollDice,
// examples.CountRolls), which the library answers in-process by default (a command, or a query not registered as
// shared, that this instance handles), and through a hub when it sends everything through one, as in the sandbox
// (SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB); with one instance the reply is this instance's.
//
// The neighbour's types are not this service's: they are sent by wire name (wireMessage), with a payload of one field
// and the reply kept as the raw JSON the neighbour wrote. A sender declares nothing to the hub, so these types have no
// schema to agree on.

import (
	"context"
	"encoding/json"
	"net/http"

	snodra "github.com/snodra/snodra-messaging-go"
)

// Toy is the toy of one service of the ring: its owner, the wire names of its command and query, and their one field.
type Toy struct {
	Owner   string
	Command string
	Query   string
	Field   string
}

// ring is the five toys, in ring order (example-a → example-b → example-c → example-d → example-e → example-a).
var ring = [5]Toy{
	{Owner: "example-a", Command: "examples.SendGreeting", Query: "examples.CountGreetings", Field: "name"},
	{Owner: "example-b", Command: "examples.Shout", Query: "examples.Reverse", Field: "text"},
	{Owner: "example-c", Command: "examples.RollDice", Query: "examples.CountRolls", Field: "player"},
	{Owner: "example-d", Command: "examples.FlipCoin", Query: "examples.CountFlips", Field: "caller"},
	{Owner: "example-e", Command: "examples.CheckPalindrome", Query: "examples.CountPalindromes", Field: "word"},
}

// toyOf is the toy owned by owner.
func toyOf(owner string) (Toy, bool) {
	for _, toy := range ring {
		if toy.Owner == owner {
			return toy, true
		}
	}
	return Toy{}, false
}

// wireMessage is a message known by its wire name only; its payload is {"<field>": value}.
type wireMessage struct {
	name   string
	fields map[string]string
}

func (m wireMessage) MessageType() string          { return m.name }
func (m wireMessage) MarshalJSON() ([]byte, error) { return json.Marshal(m.fields) }

func (t Toy) command(value string) wireMessage {
	return wireMessage{name: t.Command, fields: map[string]string{t.Field: value}}
}

func (t Toy) query(value string) wireMessage {
	return wireMessage{name: t.Query, fields: map[string]string{t.Field: value}}
}

// ToyAnswer is what the ring and toy endpoints answer: the service that owns the type, the wire name sent, and the
// reply as received.
type ToyAnswer struct {
	Target string          `json:"target"`
	Type   string          `json:"type"`
	Reply  json.RawMessage `json:"reply"`
}

func (s *server) ringRoutes(mux *http.ServeMux) {
	mux.Handle("POST /ring/command", endpoint(s.ringCommand))
	mux.Handle("GET /ring/query", endpoint(s.ringQuery))
	mux.Handle("POST /toy/command", endpoint(s.toyCommand))
	mux.Handle("GET /toy/query", endpoint(s.toyQuery))
}

// neighbour is the toy of the next service; the settings checked that it is one of the ring.
func (s *server) neighbour() Toy {
	toy, _ := toyOf(s.settings.Neighbour)
	return toy
}

func (s *server) ringCommand(r *http.Request) (int, any, error) {
	body, err := readBody(r)
	if err != nil {
		return 0, nil, err
	}
	value, err := bodyValue(body)
	if err != nil {
		return 0, nil, err
	}
	return answer(s.callRingCommand(r.Context(), value))
}

func (s *server) ringQuery(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	value, err := p.text("value", "")
	if err != nil {
		return 0, nil, err
	}
	return answer(s.callRingQuery(r.Context(), value))
}

func (s *server) toyCommand(r *http.Request) (int, any, error) {
	body, err := readBody(r)
	if err != nil {
		return 0, nil, err
	}
	value, err := bodyValue(body)
	if err != nil {
		return 0, nil, err
	}
	return answer(s.callToyCommand(r.Context(), value))
}

func (s *server) toyQuery(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	value, err := p.text("value", "")
	if err != nil {
		return 0, nil, err
	}
	return answer(s.callToyQuery(r.Context(), value))
}

// callRingCommand sends the neighbour's toy command for value through the hub: POST /ring/command, and the built-in
// schedule.
func (s *server) callRingCommand(ctx context.Context, value string) (ToyAnswer, error) {
	toy := s.neighbour()
	reply, err := snodra.Send[json.RawMessage](ctx, s.app.Commands(), toy.command(value))
	if err != nil {
		return ToyAnswer{}, err
	}
	return ToyAnswer{Target: toy.Owner, Type: toy.Command, Reply: reply}, nil
}

// callRingQuery sends the neighbour's toy query for value through the hub: GET /ring/query, and the built-in schedule.
func (s *server) callRingQuery(ctx context.Context, value string) (ToyAnswer, error) {
	toy := s.neighbour()
	reply, err := snodra.Send[json.RawMessage](ctx, s.app.Queries(), toy.query(value))
	if err != nil {
		return ToyAnswer{}, err
	}
	return ToyAnswer{Target: toy.Owner, Type: toy.Query, Reply: reply}, nil
}

// callToyCommand sends this service's own RollDice for value: POST /toy/command, and the built-in schedule.
func (s *server) callToyCommand(ctx context.Context, value string) (ToyAnswer, error) {
	roll, err := snodra.Send[Roll](ctx, s.app.Commands(), RollDice{Player: value})
	if err != nil {
		return ToyAnswer{}, err
	}
	reply, err := json.Marshal(roll)
	if err != nil {
		return ToyAnswer{}, err
	}
	return ToyAnswer{Target: s.settings.Service, Type: RollDice{}.MessageType(), Reply: reply}, nil
}

// callToyQuery sends this service's own CountRolls for value: GET /toy/query, and the built-in schedule.
func (s *server) callToyQuery(ctx context.Context, value string) (ToyAnswer, error) {
	count, err := snodra.Send[RollCount](ctx, s.app.Queries(), CountRolls{Player: value})
	if err != nil {
		return ToyAnswer{}, err
	}
	reply, err := json.Marshal(count)
	if err != nil {
		return ToyAnswer{}, err
	}
	return ToyAnswer{Target: s.settings.Service, Type: CountRolls{}.MessageType(), Reply: reply}, nil
}
