package main

import (
	"encoding/json"
	"testing"
)

func TestTheRingRunsABCDEAndNamesEachToy(t *testing.T) {
	var owners []string
	for _, toy := range ring {
		owners = append(owners, toy.Owner)
	}
	if len(owners) != 5 || owners[0] != "example-a" || owners[1] != "example-b" || owners[2] != "example-c" ||
		owners[3] != "example-d" || owners[4] != "example-e" {
		t.Fatalf("ring %v", owners)
	}
	d, ok := toyOf("example-d")
	if !ok || d.Command != "examples.FlipCoin" || d.Query != "examples.CountFlips" || d.Field != "caller" {
		t.Errorf("example-d's toy %+v", d)
	}
	e, ok := toyOf("example-e")
	if !ok || e.Command != "examples.CheckPalindrome" || e.Query != "examples.CountPalindromes" || e.Field != "word" {
		t.Errorf("example-e's toy %+v", e)
	}
	c, _ := toyOf("example-c")
	if c.Command != "examples.RollDice" || c.Query != "examples.CountRolls" || c.Field != "player" {
		t.Errorf("example-c's toy %+v", c)
	}
	if _, ok := toyOf("example-z"); ok {
		t.Error("example-z is not in the ring")
	}
}

func TestAMessageByNameCarriesTheWireNameAndTheOneField(t *testing.T) {
	d, _ := toyOf("example-d")
	command := d.command("Ada")
	if command.MessageType() != "examples.FlipCoin" {
		t.Errorf("command %s", command.MessageType())
	}
	data, err := json.Marshal(command)
	if err != nil {
		t.Fatal(err)
	}
	if string(data) != `{"caller":"Ada"}` {
		t.Errorf("payload %s", data)
	}
	query := d.query("Ada")
	if query.MessageType() != "examples.CountFlips" {
		t.Errorf("query %s", query.MessageType())
	}
}
