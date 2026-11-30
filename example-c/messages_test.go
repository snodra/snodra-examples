package main

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

func TestWireNamesAreTheContracts(t *testing.T) {
	cases := map[string]string{
		RollDice{}.MessageType():          "examples.RollDice",
		CountRolls{}.MessageType():        "examples.CountRolls",
		DiceRolled{}.MessageType():        "examples.DiceRolled",
		GreetingDelivered{}.MessageType(): "examples.GreetingDelivered",
		TextShouted{}.MessageType():       "examples.TextShouted",
		TextReversed{}.MessageType():      "examples.TextReversed",
		CoinFlipped{}.MessageType():       "examples.CoinFlipped",
		Inventory{}.MessageType():         "examples.Inventory",
		Rows{}.MessageType():              "examples.Rows",
		WatchCounter{}.MessageType():      "examples.WatchCounter",
		OpenSubscriptions{}.MessageType(): "examples.OpenSubscriptions",
		AuditNote{}.MessageType():         "examples.AuditNote",
	}
	for got, want := range cases {
		if got != want {
			t.Errorf("wire name %q, want %q", got, want)
		}
	}
}

func TestRowsWritesEveryFieldAndReadsWithoutFailAt(t *testing.T) {
	data, err := json.Marshal(Rows{Count: 3})
	if err != nil {
		t.Fatal(err)
	}
	if string(data) != `{"count":3,"failAt":0}` {
		t.Errorf("Rows wrote %s", data)
	}
	var read Rows
	if err := json.Unmarshal([]byte(`{"count": 2}`), &read); err != nil {
		t.Fatal(err)
	}
	if read != (Rows{Count: 2}) {
		t.Errorf("read %+v", read)
	}
	data, _ = json.Marshal(OpenSubscriptions{Scope: "all"})
	if string(data) != `{"scope":"all"}` {
		t.Errorf("OpenSubscriptions wrote %s", data)
	}
}

func TestNowIsRFC3339InUTCWithMillisecondsAndZ(t *testing.T) {
	at := now()
	if !strings.HasSuffix(at, "Z") {
		t.Fatalf("%s has no trailing Z", at)
	}
	if _, err := time.Parse(time.RFC3339Nano, at); err != nil {
		t.Fatalf("%s: %v", at, err)
	}
	if len(at) != len("2026-11-30T12:00:00.123Z") {
		t.Errorf("%s is not written with milliseconds", at)
	}
}
