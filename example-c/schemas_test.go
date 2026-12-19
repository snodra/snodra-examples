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

// declaredApp registers every handler the service has and returns the contracts the library builds for them. It is
// not started: Contracts reads the registrations, not a hub.
func declaredApp(t *testing.T) snodra.Contracts {
	t.Helper()
	app, err := snodra.New(
		snodra.ServiceName("example-c"),
		snodra.HubAddress("127.0.0.1:1"),
		snodra.WithStore(snodra.NewMemoryMessageStore()),
		snodra.WithEventStore(snodra.NewMemoryEventStore()),
	)
	if err != nil {
		t.Fatal(err)
	}
	payments := newPayments()
	for _, err := range []error{
		registerDice(app, newDice(app)),
		registerShared(app, newShared("example-c", "test")),
		registerEvents(app, newEventsSeen(), payments),
		registerAudit(app, newAudit()),
		registerPayments(app, payments),
		registerGateway(app, newPartner("http://partner.test", testReplyWebhook, testReplyTopic)),
		registerPaymentSaga(app, payments),
		registerFacts(app, "example-c", "test", payments),
	} {
		if err != nil {
			t.Fatal(err)
		}
	}
	contracts, err := app.Contracts()
	if err != nil {
		t.Fatal(err)
	}
	return contracts
}

// TestSchemasMatchContracts: every override the library's contracts carry is the checked-in file of
// contracts/schemas/, byte for byte, and the embedded copies are exactly that directory.
func TestSchemasMatchContracts(t *testing.T) {
	payloads := []snodra.Message{
		GreetingDelivered{}, TextShouted{}, TextReversed{}, DiceRolled{}, CoinFlipped{},
		PalindromeChecked{},
		Inventory{}, Rows{}, WatchCounter{}, OpenSubscriptions{}, AuditNote{},
		OrderFacts{},
	}
	payloads = append(payloads, storyEvents()...)
	responses := []snodra.Message{Inventory{}, Rows{}, WatchCounter{}, OpenSubscriptions{}, OrderFacts{}}
	contracts := declaredApp(t)
	messages := map[string]snodra.MessageContract{}
	for _, c := range contracts.Messages {
		messages[c.Type] = c
	}
	events := map[string]snodra.EventContract{}
	for _, c := range contracts.Events {
		events[c.Type] = c
	}
	for _, m := range payloads {
		typ := m.MessageType()
		if c, ok := messages[typ]; ok {
			if !bytes.Equal(c.Schema, contract(t, typ+".json")) {
				t.Errorf("%s: the contract differs from contracts/schemas/%s.json", typ, typ)
			}
			continue
		}
		if c, ok := events[typ]; ok {
			if !bytes.Equal(c.Schema, contract(t, typ+".json")) {
				t.Errorf("%s: the event contract differs from contracts/schemas/%s.json", typ, typ)
			}
			continue
		}
		t.Errorf("%s has no contract", typ)
	}
	for _, m := range responses {
		typ := m.MessageType()
		c, ok := messages[typ]
		if !ok || !bytes.Equal(c.ResponseSchema, contract(t, typ+".response.json")) {
			t.Errorf("%s: the response contract differs from contracts/schemas/%s.response.json", typ, typ)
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
