package main

import (
	"context"
	"encoding/json"
	"testing"
	"time"

	snodra "github.com/snodra/snodra-messaging-go"
)

// testApp is an App on the in-memory stores, never started: its own handlers answer in-process.
func testApp(t *testing.T) (*snodra.App, *snodra.MemoryMessageStore) {
	t.Helper()
	store := snodra.NewMemoryMessageStore()
	app, err := snodra.New(
		snodra.ServiceName("example-c"),
		snodra.HubAddress("localhost:7000"), // never connected: the app is not started
		snodra.WithStore(store),
		snodra.WithEventStore(snodra.NewMemoryEventStore()),
	)
	if err != nil {
		t.Fatal(err)
	}
	return app, store
}

// outbox is what the store's outbox holds now.
func outbox(t *testing.T, store *snodra.MemoryMessageStore) []snodra.OutboxEntry {
	t.Helper()
	entries, err := store.Outbox().Claim(context.Background(), "test", time.Minute, 100)
	if err != nil {
		t.Fatal(err)
	}
	return entries
}

func TestRollDiceReplyAndEvent(t *testing.T) {
	app, store := testApp(t)
	if err := registerDice(app, newDice(app)); err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()

	roll, err := snodra.Send[Roll](ctx, app.Commands(), RollDice{Player: "abc"})
	if err != nil {
		t.Fatal(err)
	}
	if roll != (Roll{Player: "abc", Value: 4}) {
		t.Fatalf("roll %+v, want abc 4 (len 3 %% 6 + 1)", roll)
	}

	entries := outbox(t, store)
	if len(entries) != 1 {
		t.Fatalf("%d outbox entries, want 1", len(entries))
	}
	entry := entries[0]
	if entry.Type != "examples.DiceRolled" {
		t.Errorf("type %s", entry.Type)
	}
	if entry.Key == nil || *entry.Key != "abc" {
		t.Errorf("key %v, want abc", entry.Key)
	}
	var event DiceRolled
	if err := json.Unmarshal(entry.Payload, &event); err != nil {
		t.Fatal(err)
	}
	if event.Player != "abc" || event.Value != 4 {
		t.Errorf("event %+v", event)
	}
	if _, err := time.Parse(time.RFC3339Nano, event.At); err != nil {
		t.Errorf("at %q: %v", event.At, err)
	}
}

func TestRollValueIsLengthInCodePointsModSixPlusOne(t *testing.T) {
	for player, want := range map[string]int64{"": 1, "Ada": 4, "abcdef": 1, "abcdefg": 2, "é": 2} {
		if got := rollValue(player); got != want {
			t.Errorf("rollValue(%q) = %d, want %d", player, got, want)
		}
	}
}

func TestCountRolls(t *testing.T) {
	app, _ := testApp(t)
	if err := registerDice(app, newDice(app)); err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()

	count, err := snodra.Send[RollCount](ctx, app.Queries(), CountRolls{Player: "nobody"})
	if err != nil {
		t.Fatal(err)
	}
	if count != (RollCount{Player: "nobody", Count: 0}) {
		t.Errorf("count %+v, want 0 for a player never seen", count)
	}
	for range 2 {
		if _, err := snodra.Send[Roll](ctx, app.Commands(), RollDice{Player: "Ada"}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := snodra.Send[Roll](ctx, app.Commands(), RollDice{Player: "Bob"}); err != nil {
		t.Fatal(err)
	}
	count, err = snodra.Send[RollCount](ctx, app.Queries(), CountRolls{Player: "Ada"})
	if err != nil {
		t.Fatal(err)
	}
	if count != (RollCount{Player: "Ada", Count: 2}) {
		t.Errorf("count %+v, want Ada 2", count)
	}
}
