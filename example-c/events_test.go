package main

import (
	"fmt"
	"testing"
)

func TestEventsAreKeptNewestLastWithTheirTypeAndPayload(t *testing.T) {
	seen := newEventsSeen()
	seen.add(TextShouted{Text: "ADA", At: "2026-11-30T12:00:00.123Z"})
	seen.add(DiceRolled{Player: "Ada", Value: 4, At: "2026-11-30T12:00:01.456Z"})
	all := seen.seen("", "")
	if len(all) != 2 {
		t.Fatalf("%d events", len(all))
	}
	if all[0].Type != "examples.TextShouted" {
		t.Errorf("first %s", all[0].Type)
	}
	if string(all[1].Payload) != `{"player":"Ada","value":4,"at":"2026-11-30T12:00:01.456Z"}` {
		t.Errorf("payload %s", all[1].Payload)
	}
}

func TestTheFiltersMatchTheTypeExactlyAndAnyStringCaseSensitively(t *testing.T) {
	seen := newEventsSeen()
	seen.add(TextShouted{Text: "HELLO-ADA", At: "2026-11-30T12:00:00.123Z"})
	seen.add(DiceRolled{Player: "ada", Value: 7, At: "2026-11-30T12:00:01.456Z"})
	cases := []struct {
		typ, contains string
		want          int
	}{
		{"examples.DiceRolled", "", 1},
		{"examples.Dice", "", 0},
		{"", "ADA", 1},
		{"", "ada", 1},
		{"", "12:00", 2}, // any field, `at` too
		{"", "7", 0},     // numbers are not strings
		{"examples.TextShouted", "ada", 0},
	}
	for _, c := range cases {
		if got := len(seen.seen(c.typ, c.contains)); got != c.want {
			t.Errorf("seen(%q, %q) = %d, want %d", c.typ, c.contains, got, c.want)
		}
	}
	if seen.seen("examples.Nothing", "") == nil {
		t.Error("no match must be an empty list, not null")
	}
}

func TestOnlyTheLast200AreKept(t *testing.T) {
	seen := newEventsSeen()
	for n := range eventsKept + 5 {
		seen.add(TextShouted{Text: fmt.Sprintf("T%d", n), At: "2026-11-30T12:00:00.123Z"})
	}
	all := seen.seen("", "")
	if len(all) != eventsKept {
		t.Fatalf("%d kept", len(all))
	}
	if string(all[0].Payload) != `{"text":"T5","at":"2026-11-30T12:00:00.123Z"}` {
		t.Errorf("oldest kept %s", all[0].Payload)
	}
}
