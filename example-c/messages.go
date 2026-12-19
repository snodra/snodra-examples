package main

// The message types example-c handles, consumes, publishes or sends, as contracts/messages.md fixes them: wire names,
// fields and replies, every one version 1.
//
// A type more than one service declares (the five shared queries, the six toy events, the audit note) declares the
// checked-in schema of contracts/schemas/ as its override, byte for byte (schemas.go): JSONSchema() for the payload or
// the event, ResponseJSONSchema() on the request type for the whole response (its reply, item, or initial and update
// types are plain structures with no wire name). The toy's own types are example-c's alone, and the library generates
// their documents.
//
// `at` is an RFC 3339 timestamp kept as the text it was written as (now() for the ones this service writes), so an
// event this service shows (GET /events/seen, GET /audit/handled) is the event as it arrived, whichever library wrote
// it.

import "time"

// now is the `at` of a message: RFC 3339 in UTC with milliseconds and a trailing Z.
func now() string {
	return time.Now().UTC().Format("2006-01-02T15:04:05.000Z07:00")
}

// ---- The toy of example-c (contracts/messages.md, "The toys") ----------------------------------------------------

// RollDice is the command example-c owns: roll for player.
type RollDice struct {
	Player string `json:"player"`
}

func (RollDice) MessageType() string { return "examples.RollDice" }

// Roll answers RollDice: value is len(player) % 6 + 1.
type Roll struct {
	Player string `json:"player"`
	Value  int64  `json:"value"`
}

// CountRolls is the query example-c owns: how many rolls for player this instance handled.
type CountRolls struct {
	Player string `json:"player"`
}

func (CountRolls) MessageType() string { return "examples.CountRolls" }

// RollCount answers CountRolls.
type RollCount struct {
	Player string `json:"player"`
	Count  int64  `json:"count"`
}

// DiceRolled is published while handling RollDice, keyed by player. Shared schema.
type DiceRolled struct {
	Player string `json:"player"`
	Value  int64  `json:"value"`
	At     string `json:"at"`
}

func (DiceRolled) MessageType() string { return "examples.DiceRolled" }
func (DiceRolled) JSONSchema() []byte  { return schema("examples.DiceRolled.json") }

// ---- The other services' toy events, which every service consumes (shared schemas) ----------------------------

// GreetingDelivered is published by example-a while handling examples.SendGreeting.
type GreetingDelivered struct {
	ID   string `json:"id"`
	Name string `json:"name"`
	At   string `json:"at"`
}

func (GreetingDelivered) MessageType() string { return "examples.GreetingDelivered" }
func (GreetingDelivered) JSONSchema() []byte  { return schema("examples.GreetingDelivered.json") }

// TextShouted is published by example-b while handling examples.Shout: text is the shouted text.
type TextShouted struct {
	Text string `json:"text"`
	At   string `json:"at"`
}

func (TextShouted) MessageType() string { return "examples.TextShouted" }
func (TextShouted) JSONSchema() []byte  { return schema("examples.TextShouted.json") }

// TextReversed is published by example-b while handling examples.Reverse: text is the reversed text.
type TextReversed struct {
	Text string `json:"text"`
	At   string `json:"at"`
}

func (TextReversed) MessageType() string { return "examples.TextReversed" }
func (TextReversed) JSONSchema() []byte  { return schema("examples.TextReversed.json") }

// CoinFlipped is published by example-d while handling examples.FlipCoin: side is heads or tails.
type CoinFlipped struct {
	Caller string `json:"caller"`
	Side   string `json:"side"`
	At     string `json:"at"`
}

func (CoinFlipped) MessageType() string { return "examples.CoinFlipped" }
func (CoinFlipped) JSONSchema() []byte  { return schema("examples.CoinFlipped.json") }

// PalindromeChecked is published by example-e while handling examples.CheckPalindrome: palindrome is the reply's.
type PalindromeChecked struct {
	Word       string `json:"word"`
	Palindrome bool   `json:"palindrome"`
	At         string `json:"at"`
}

func (PalindromeChecked) MessageType() string { return "examples.PalindromeChecked" }
func (PalindromeChecked) JSONSchema() []byte {
	return schema("examples.PalindromeChecked.json")
}

// ---- The shared queries, which all five services serve (shared schemas) ----------------------------------------

// Inventory is a shared query: how many of item the answering instance holds.
type Inventory struct {
	Item string `json:"item"`
}

func (Inventory) MessageType() string        { return "examples.Inventory" }
func (Inventory) JSONSchema() []byte         { return schema("examples.Inventory.json") }
func (Inventory) ResponseJSONSchema() []byte { return schema("examples.Inventory.response.json") }

// InventoryLevel answers Inventory: count is fixed per service, answered counts this instance's answers, this one
// included.
type InventoryLevel struct {
	Service  string `json:"service"`
	Instance string `json:"instance"`
	Item     string `json:"item"`
	Count    int64  `json:"count"`
	Answered int64  `json:"answered"`
}

// Rows is a shared streaming query: count rows, the handler failing on row failAt when it is above 0. A sender writes
// every field, so failAt is written as 0 too.
type Rows struct {
	Count  int64 `json:"count"`
	FailAt int64 `json:"failAt"`
}

func (Rows) MessageType() string        { return "examples.Rows" }
func (Rows) JSONSchema() []byte         { return schema("examples.Rows.json") }
func (Rows) ResponseJSONSchema() []byte { return schema("examples.Rows.response.json") }

// Row is one item of a Rows stream: the answering service and instance, and the row number n (1 to count).
type Row struct {
	Service  string `json:"service"`
	Instance string `json:"instance"`
	N        int64  `json:"n"`
}

// WatchCounter is a shared subscription query on the in-memory counter name of every instance.
type WatchCounter struct {
	Name string `json:"name"`
}

func (WatchCounter) MessageType() string        { return "examples.WatchCounter" }
func (WatchCounter) JSONSchema() []byte         { return schema("examples.WatchCounter.json") }
func (WatchCounter) ResponseJSONSchema() []byte { return schema("examples.WatchCounter.response.json") }

// Counter is the initial result of WatchCounter: the current value of one instance's counter.
type Counter struct {
	Service  string `json:"service"`
	Instance string `json:"instance"`
	Name     string `json:"name"`
	Value    int64  `json:"value"`
}

// CounterChanged is an update of WatchCounter: the counter name of service / instance now has value.
type CounterChanged struct {
	Service  string `json:"service"`
	Instance string `json:"instance"`
	Name     string `json:"name"`
	Value    int64  `json:"value"`
}

// OpenSubscriptions is a shared query: how many subscriptions the answering instance serves now. scope is reserved,
// always "all".
type OpenSubscriptions struct {
	Scope string `json:"scope"`
}

func (OpenSubscriptions) MessageType() string { return "examples.OpenSubscriptions" }
func (OpenSubscriptions) JSONSchema() []byte  { return schema("examples.OpenSubscriptions.json") }
func (OpenSubscriptions) ResponseJSONSchema() []byte {
	return schema("examples.OpenSubscriptions.response.json")
}

// SubscriptionCount answers OpenSubscriptions.
type SubscriptionCount struct {
	Service  string `json:"service"`
	Instance string `json:"instance"`
	Open     int64  `json:"open"`
}

// ---- The audit note, which every service publishes and consumes (shared schema) --------------------------------

// AuditNote is published by POST /audit/notes, keyed by key; every service's audit processor handles it.
type AuditNote struct {
	Key  string `json:"key"`
	Text string `json:"text"`
	At   string `json:"at"`
}

func (AuditNote) MessageType() string { return "examples.AuditNote" }
func (AuditNote) JSONSchema() []byte  { return schema("examples.AuditNote.json") }
