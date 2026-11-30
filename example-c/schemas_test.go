package main

import (
	"bytes"
	"os"
	"path/filepath"
	"sort"
	"testing"

	snodra "github.com/snodra/snodra-messaging-go"
)

// contract is the checked-in file contracts/schemas/<name>.
func contract(t *testing.T, name string) []byte {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("..", "contracts", "schemas", name))
	if err != nil {
		t.Fatalf("%s: %v", name, err)
	}
	return data
}

// TestSchemasMatchContracts: every override example-c declares is the checked-in file of contracts/schemas/, byte
// for byte, and the embedded copies are exactly that directory.
func TestSchemasMatchContracts(t *testing.T) {
	payloads := []snodra.Message{
		GreetingDelivered{}, TextShouted{}, TextReversed{}, DiceRolled{}, CoinFlipped{},
		Inventory{}, Rows{}, WatchCounter{}, OpenSubscriptions{}, AuditNote{},
		OrderFacts{},
	}
	payloads = append(payloads, storyEvents()...)
	for _, m := range payloads {
		override, ok := m.(snodra.SchemaOverride)
		if !ok {
			t.Errorf("%s declares no schema override", m.MessageType())
			continue
		}
		name := m.MessageType() + ".json"
		if !bytes.Equal(override.JSONSchema(), contract(t, name)) {
			t.Errorf("%s: the override differs from contracts/schemas/%s", m.MessageType(), name)
		}
	}
	responses := []snodra.Message{Inventory{}, Rows{}, WatchCounter{}, OpenSubscriptions{}, OrderFacts{}}
	for _, m := range responses {
		override, ok := m.(snodra.ResponseSchemaOverride)
		if !ok {
			t.Errorf("%s declares no response schema override", m.MessageType())
			continue
		}
		name := m.MessageType() + ".response.json"
		if !bytes.Equal(override.ResponseJSONSchema(), contract(t, name)) {
			t.Errorf("%s: the response override differs from contracts/schemas/%s", m.MessageType(), name)
		}
	}

	// Every file of contracts/schemas/ is the override of one of these types.
	declared := len(payloads) + len(responses)
	if entries, err := os.ReadDir(filepath.Join("..", "contracts", "schemas")); err != nil || len(entries) != declared {
		t.Errorf("%d overrides declared, contracts/schemas has %d files (%v)", declared, len(entries), err)
	}

	// The copies in schemas/ are the whole directory, nothing more and nothing less.
	entries, err := os.ReadDir(filepath.Join("..", "contracts", "schemas"))
	if err != nil {
		t.Fatal(err)
	}
	var want []string
	for _, e := range entries {
		want = append(want, e.Name())
	}
	got := embeddedSchemaNames()
	sort.Strings(got)
	sort.Strings(want)
	if len(got) != len(want) {
		t.Fatalf("embedded %v, contracts/schemas has %v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("embedded %v, contracts/schemas has %v", got, want)
		}
		if !bytes.Equal(schema(want[i]), contract(t, want[i])) {
			t.Errorf("schemas/%s differs from contracts/schemas/%s", want[i], want[i])
		}
	}
}

// The toy's and the payments' own types, and the payment saga's private ones, are example-c's alone: the library
// generates their documents.
func TestOwnTypesHaveNoOverride(t *testing.T) {
	for _, m := range []snodra.Message{
		RollDice{}, CountRolls{},
		AuthorizePayment{}, CapturePayment{}, RefundPayment{}, GetPayment{}, ListPayments{}, WatchPayment{},
		PaymentRequested{}, SubmitToGateway{}, PollGateway{}, GatewayAnswered{},
	} {
		if _, ok := m.(snodra.SchemaOverride); ok {
			t.Errorf("%s declares a schema override", m.MessageType())
		}
		if _, ok := m.(snodra.ResponseSchemaOverride); ok {
			t.Errorf("%s declares a response schema override", m.MessageType())
		}
	}
}

func TestSchemaPanicsOnAFileThatIsNotEmbedded(t *testing.T) {
	defer func() {
		if recover() == nil {
			t.Fatal("no panic for a missing schema")
		}
	}()
	schema("examples.Nothing.json")
}
