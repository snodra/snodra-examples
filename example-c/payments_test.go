package main

import (
	"context"
	"encoding/json"
	"errors"
	"reflect"
	"sync"
	"sync/atomic"
	"testing"

	snodra "github.com/snodra/snodra-messaging-go"
)

// paymentUpdates records what Payments emits to the WatchPayment subscriptions.
type paymentUpdates struct {
	mu      sync.Mutex
	updates []Payment
}

func (e *paymentUpdates) Emit(_ func(WatchPayment) bool, update Payment) int {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.updates = append(e.updates, update)
	return 1
}

func (e *paymentUpdates) statuses() []string {
	e.mu.Lock()
	defer e.mu.Unlock()
	statuses := []string{}
	for _, u := range e.updates {
		statuses = append(statuses, u.Status)
	}
	return statuses
}

func authorizeOf(id, order, customer string) AuthorizePayment {
	return AuthorizePayment{PaymentID: id, OrderID: order, Customer: customer, Amount: 20}
}

func TestAuthorizeRecordsPendingOnce(t *testing.T) {
	p := newPayments()
	reply, recorded := p.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	if !recorded || reply != (PaymentStatus{PaymentID: "pay-1", Status: "PENDING"}) {
		t.Fatalf("first: %+v, %t", reply, recorded)
	}
	again, recorded := p.authorize(AuthorizePayment{PaymentID: "pay-1", OrderID: "ord-2", Customer: "bob", Amount: 5})
	if recorded || again != reply {
		t.Fatalf("second: %+v, %t", again, recorded)
	}
	want := Payment{PaymentID: "pay-1", OrderID: "ord-1", Customer: "ada", Amount: 20, Status: "PENDING"}
	if got := p.get("pay-1"); got != want {
		t.Errorf("got %+v, want %+v (the second changed nothing)", got, want)
	}
}

func TestAnUnknownPaymentIsWrittenUnknown(t *testing.T) {
	if got := newPayments().get("pay-x"); got != (Payment{PaymentID: "pay-x", Status: "UNKNOWN"}) {
		t.Errorf("%+v", got)
	}
}

func TestCaptureNeedsAnAuthorizedPayment(t *testing.T) {
	p := newPayments()
	if _, _, err := p.capture("pay-1"); err == nil {
		t.Error("an unknown payment was captured")
	}
	p.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	if _, _, err := p.capture("pay-1"); err == nil {
		t.Error("a PENDING payment was captured")
	}
	if _, ok, err := p.settle("pay-1", "AUTHORIZED", ""); !ok || err != nil {
		t.Fatal("not authorized")
	}
	reply, event, err := p.capture("pay-1")
	if err != nil || reply != (PaymentStatus{PaymentID: "pay-1", Status: "CAPTURED"}) {
		t.Fatalf("capture: %+v, %v", reply, err)
	}
	if event == nil || event.PaymentID != "pay-1" || event.OrderID != "ord-1" || event.Amount != 20 || event.At == "" {
		t.Fatalf("event %+v", event)
	}
	reply, event, err = p.capture("pay-1")
	if err != nil || reply.Status != "CAPTURED" || event != nil {
		t.Fatalf("again: %+v, %+v, %v", reply, event, err)
	}
}

func TestCaptureIsRefusedForANocaptureCustomer(t *testing.T) {
	p := newPayments()
	p.authorize(authorizeOf("pay-1", "ord-1", "nocapture-ada"))
	p.settle("pay-1", "AUTHORIZED", "")
	if _, _, err := p.capture("pay-1"); err == nil {
		t.Fatal("captured")
	}
	if got := p.get("pay-1").Status; got != "AUTHORIZED" {
		t.Errorf("status %s after a refused capture", got)
	}
}

func TestRefundNeverFails(t *testing.T) {
	p := newPayments()
	reply, event := p.refund("pay-1")
	if reply != (PaymentStatus{PaymentID: "pay-1", Status: "UNKNOWN"}) || event != nil {
		t.Fatalf("unknown: %+v, %+v", reply, event)
	}
	if got := p.list(""); len(got) != 0 {
		t.Fatalf("a refund of an unknown payment recorded %+v", got)
	}
	p.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	p.settle("pay-1", "AUTHORIZED", "")
	reply, event = p.refund("pay-1")
	if reply.Status != "REFUNDED" || event == nil || event.Amount != 20 || event.OrderID != "ord-1" {
		t.Fatalf("authorized: %+v, %+v", reply, event)
	}
	reply, event = p.refund("pay-1")
	if reply.Status != "REFUNDED" || event != nil {
		t.Fatalf("again: %+v, %+v", reply, event)
	}
	p.authorize(authorizeOf("pay-2", "ord-2", "ada"))
	p.settle("pay-2", "DECLINED", "DECLINED")
	if reply, event = p.refund("pay-2"); reply.Status != "DECLINED" || event != nil {
		t.Fatalf("declined: %+v, %+v", reply, event)
	}
}

func TestAFinalStatusIsNotOverwritten(t *testing.T) {
	p := newPayments()
	p.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	p.refund("pay-1")
	if _, ok, err := p.settle("pay-1", "DECLINED", "TIMEOUT"); ok || err != nil {
		t.Fatalf("a REFUNDED payment was declined: %t, %v", ok, err)
	}
	if _, ok, err := p.settle("pay-1", "AUTHORIZED", ""); ok || err != nil {
		t.Fatalf("a REFUNDED payment was authorized: %t, %v", ok, err)
	}
	if got := p.get("pay-1"); got.Status != "REFUNDED" || got.Reason != "" {
		t.Errorf("%+v", got)
	}
	if _, ok, err := p.settle("pay-unknown", "AUTHORIZED", ""); ok || err != nil {
		t.Errorf("an unknown payment was settled: %t, %v", ok, err)
	}
}

func TestASettleRunAgainGivesTheSameOutcome(t *testing.T) {
	p := newPayments()
	p.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	at, ok, err := p.settle("pay-1", "DECLINED", "TIMEOUT")
	if !ok || at == "" || err != nil {
		t.Fatalf("%q, %t, %v", at, ok, err)
	}
	// The saga's handler run again (its transaction rolled back): the same outcome, the same `at`, one fact.
	again, ok, err := p.settle("pay-1", "DECLINED", "TIMEOUT")
	if !ok || again != at || err != nil {
		t.Fatalf("again: %q, %t, %v", again, ok, err)
	}
	if _, facts := p.facts("ord-1"); len(facts) != 1 {
		t.Errorf("facts %+v", facts)
	}
	// A DECLINED payment is not overwritten either: another reason is another outcome of the saga.
	if _, ok, err := p.settle("pay-1", "DECLINED", "UNKNOWN_OUTCOME"); ok || !errors.Is(err, errOutcomeTaken) {
		t.Errorf("another reason on a DECLINED payment: %t, %v", ok, err)
	}
	if got := p.get("pay-1"); got.Status != "DECLINED" || got.Reason != "TIMEOUT" {
		t.Errorf("%+v", got)
	}
}

// A failed publish is taken back: the fact always goes, the status only while it is still the event's.
func TestUndoAlwaysRemovesTheFact(t *testing.T) {
	p := newPayments()
	p.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	p.settle("pay-1", "AUTHORIZED", "")
	_, captured, _ := p.capture("pay-1")
	p.undo("pay-1", captured.MessageType(), captured.At)
	if got := p.get("pay-1").Status; got != "AUTHORIZED" {
		t.Errorf("status after the undo of the capture: %s", got)
	}
	_, captured, _ = p.capture("pay-1")
	_, refunded := p.refund("pay-1") // the payment moved on before the capture's publish failed
	p.undo("pay-1", captured.MessageType(), captured.At)
	status, facts := p.facts("ord-1")
	if status != "REFUNDED" || len(facts) != 2 || facts[1] != (Fact{Type: refunded.MessageType(), At: refunded.At}) {
		t.Errorf("after the undo of a capture the payment moved on from: %s %+v", status, facts)
	}
}

func TestListByPrefixInOrder(t *testing.T) {
	p := newPayments()
	for _, id := range []string{"pay-b", "pay-a", "other-1", "pay-c"} {
		p.authorize(authorizeOf(id, "ord-"+id, "ada"))
	}
	ids := func(list []Payment) []string {
		out := []string{}
		for _, x := range list {
			out = append(out, x.PaymentID)
		}
		return out
	}
	if got := ids(p.list("pay-")); !reflect.DeepEqual(got, []string{"pay-b", "pay-a", "pay-c"}) {
		t.Errorf("pay-: %v", got)
	}
	if got := ids(p.list("")); !reflect.DeepEqual(got, []string{"pay-b", "pay-a", "other-1", "pay-c"}) {
		t.Errorf("all: %v", got)
	}
	if got := p.list("none-"); got == nil || len(got) != 0 {
		t.Errorf("none: %#v", got)
	}
}

func TestFactsOfAnOrder(t *testing.T) {
	p := newPayments()
	status, facts := p.facts("ord-1")
	if status != "UNKNOWN" || facts == nil || len(facts) != 0 {
		t.Fatalf("unknown order: %s %#v", status, facts)
	}
	p.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	if status, facts = p.facts("ord-1"); status != "PENDING" || len(facts) != 0 {
		t.Fatalf("pending: %s %+v (PaymentRequested is no fact: it is example-c's own)", status, facts)
	}
	authorizedAt, _, _ := p.settle("pay-1", "AUTHORIZED", "")
	_, captured, _ := p.capture("pay-1")
	_, refunded := p.refund("pay-1")
	status, facts = p.facts("ord-1")
	want := []Fact{
		{Type: "payments.PaymentAuthorized", At: authorizedAt},
		{Type: "payments.PaymentCaptured", At: captured.At},
		{Type: "payments.PaymentRefunded", At: refunded.At},
	}
	if status != "REFUNDED" || !reflect.DeepEqual(facts, want) {
		t.Errorf("got %s %+v, want REFUNDED %+v", status, facts, want)
	}
	// The status is that of the last payment recorded with the order.
	p.authorize(authorizeOf("pay-2", "ord-1", "ada"))
	if status, _ = p.facts("ord-1"); status != "PENDING" {
		t.Errorf("the last payment's status: %s", status)
	}
	if last, ok := p.byOrder("ord-1"); !ok || last.PaymentID != "pay-2" {
		t.Errorf("byOrder: %+v %t", last, ok)
	}
}

func TestAStatusChangeIsEmittedAndAFlagAloneIsNot(t *testing.T) {
	p := newPayments()
	updates := &paymentUpdates{}
	p.updates = updates
	p.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	p.settle("pay-1", "AUTHORIZED", "")
	p.orderCancelled("ord-1")
	p.settled("ord-1")
	p.refund("pay-1")
	if got := updates.statuses(); !reflect.DeepEqual(got, []string{"PENDING", "AUTHORIZED", "REFUNDED"}) {
		t.Errorf("paymentUpdates %v", got)
	}
	if got := p.get("pay-1"); !got.OrderCancelled || !got.Settled {
		t.Errorf("flags %+v", got)
	}
	p.orderCancelled("ord-unknown") // nothing to do
}

// The handlers on an app (in-process): authorize publishes payments.PaymentRequested once, keyed by the order.
func TestTheAuthorizeHandlerPublishesPaymentRequestedOnce(t *testing.T) {
	app, store := testApp(t)
	payments := newPayments()
	if err := registerPayments(app, payments); err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	for range 2 {
		reply, err := snodra.Send[PaymentStatus](ctx, app.Commands(), authorizeOf("pay-1", "ord-1", "ada"))
		if err != nil || reply.Status != "PENDING" {
			t.Fatalf("%+v, %v", reply, err)
		}
	}
	entries := outbox(t, store)
	if len(entries) != 1 || entries[0].Type != "payments.PaymentRequested" || *entries[0].Key != "ord-1" {
		t.Fatalf("outbox %+v", entries)
	}
	var requested PaymentRequested
	if err := json.Unmarshal(entries[0].Payload, &requested); err != nil {
		t.Fatal(err)
	}
	if requested.PaymentID != "pay-1" || requested.Customer != "ada" || requested.Amount != 20 {
		t.Errorf("%+v", requested)
	}

	// A refused capture is a failed handler: HANDLER_ERROR.
	_, err := snodra.Send[PaymentStatus](ctx, app.Commands(), CapturePayment{PaymentID: "pay-1"})
	var hub *snodra.Error
	if !errors.As(err, &hub) || hub.Code != snodra.CodeHandlerError {
		t.Fatalf("capture of a PENDING payment: %v", err)
	}
	refunded, err := snodra.Send[PaymentStatus](ctx, app.Commands(), RefundPayment{PaymentID: "pay-1"})
	if err != nil || refunded.Status != "REFUNDED" {
		t.Fatalf("refund: %+v, %v", refunded, err)
	}
	// The outbox holds both events (the earlier claim lapses for the same claimer).
	if entries = outbox(t, store); len(entries) != 2 || entries[1].Type != "payments.PaymentRefunded" {
		t.Fatalf("outbox after the refund %+v", entries)
	}
	got, err := snodra.Send[Payment](ctx, app.Queries(), GetPayment{PaymentID: "pay-1"})
	if err != nil || got.Status != "REFUNDED" {
		t.Fatalf("get: %+v, %v", got, err)
	}
}

// POST /payments: every field keeps its JSON type (contracts/http.md), an integer being any JSON number with an
// integral value; paymentId is pay-<orderId> when left out.
func TestAPaymentBodyKeepsItsJSONTypes(t *testing.T) {
	got, err := paymentRequest([]byte(`{"orderId":"ord-1","customer":"ada","amount":20}`))
	if err != nil || got != (AuthorizePayment{PaymentID: "pay-ord-1", OrderID: "ord-1", Customer: "ada", Amount: 20}) {
		t.Fatalf("%+v, %v", got, err)
	}
	got, err = paymentRequest([]byte(`{"orderId":"ord-1","customer":"ada","amount":20,"paymentId":"p-1"}`))
	if err != nil || got.PaymentID != "p-1" {
		t.Fatalf("%+v, %v", got, err)
	}
	// An integer is any JSON number with an integral value.
	for body, amount := range map[string]int64{
		`{"orderId":"ord-1","customer":"ada","amount":3.0}`:        3,
		`{"orderId":"ord-1","customer":"ada","amount":3e0}`:        3,
		`{"orderId":"ord-1","customer":"ada","amount":2e1}`:        20,
		`{"orderId":"ord-1","customer":"ada","amount":0.3E2}`:      30,
		`{"orderId":"ord-1","customer":"ada","amount":2147483647}`: 2147483647,
	} {
		got, err := paymentRequest([]byte(body))
		if err != nil || got.Amount != amount {
			t.Errorf("%s: %+v, %v; want amount %d", body, got, err, amount)
		}
	}
	for _, body := range []string{
		``, `[]`, `{}`, `null`,
		`{"customer":"ada","amount":20}`,
		`{"orderId":" ","customer":"ada","amount":20}`,
		`{"orderId":"ord-1","customer":"ada"}`,
		`{"orderId":"ord-1","customer":"ada","amount":0}`,
		`{"orderId":"ord-1","customer":"ada","amount":-3}`,
		`{"orderId":"ord-1","customer":"ada","amount":"20"}`,
		`{"orderId":"ord-1","customer":"ada","amount":20.5}`,
		`{"orderId":"ord-1","customer":"ada","amount":3.5}`,
		`{"orderId":"ord-1","customer":"ada","amount":0.35e1}`,
		`{"orderId":"ord-1","customer":"ada","amount":true}`,
		`{"orderId":"ord-1","customer":"ada","amount":1e30}`,
		`{"orderId":"ord-1","customer":"ada","amount":9223372036854775808}`,
		`{"orderId":"ord-1","customer":"ada","amount":3000000000}`,
		`{"orderId":"ord-1","customer":"ada","amount":2147483648}`,
		`{"orderId":"ord-1","customer":"ada","amount":3e9}`,
		`{"orderId":"ord-1","customer":"ada","amount":1e400}`,
		`{"orderId":"ord-1","customer":"ada","amount":0.0}`,
		`{"orderId":"ord-1","customer":"ada","amount":null}`,
		`{"orderId":1,"customer":"ada","amount":20}`,
		`{"orderId":"ord-1","customer":true,"amount":20}`,
		`{"orderId":"ord-1","customer":null,"amount":20}`,
		`{"orderId":"ord-1","customer":["ada"],"amount":20}`,
		`{"orderId":"ord-1","customer":{"a":1},"amount":20}`,
		`{"orderId":"ord-1","customer":"ada","amount":20,"paymentId":null}`,
		`{"orderId":"ord-1","customer":"ada","amount":20,"paymentId":""}`,
		`{"orderId":"ord-1","customer":"ada","amount":20,"paymentId":7}`,
	} {
		_, err := paymentRequest([]byte(body))
		var api *apiError
		if !errors.As(err, &api) || api.Code != "BAD_REQUEST" {
			t.Errorf("%s: %v, want BAD_REQUEST", body, err)
		}
	}
}

// failingStore is the in-memory message store whose outbox refuses every append while fail is set.
type failingStore struct {
	*snodra.MemoryMessageStore
	fail atomic.Bool
}

func (s *failingStore) Outbox() snodra.OutboxStore {
	return failingOutbox{OutboxStore: s.MemoryMessageStore.Outbox(), fail: &s.fail}
}

type failingOutbox struct {
	snodra.OutboxStore
	fail *atomic.Bool
}

func (o failingOutbox) Append(ctx context.Context, entry snodra.OutboxEntry) error {
	if o.fail.Load() {
		return errors.New("the outbox is down")
	}
	return o.OutboxStore.Append(ctx, entry)
}

// A command whose event cannot be published takes its change back and fails with the retryable marker, which a
// saga's relay sends again; a caller gets HANDLER_ERROR.
func TestACommandWhoseEventCannotBePublishedFailsRetryably(t *testing.T) {
	store := &failingStore{MemoryMessageStore: snodra.NewMemoryMessageStore()}
	app, err := snodra.New(snodra.ServiceName("example-c"), snodra.HubAddress("localhost:7000"), snodra.WithStore(store),
		snodra.WithEventStore(snodra.NewMemoryEventStore()))
	if err != nil {
		t.Fatal(err)
	}
	payments := newPayments()
	if err := registerPayments(app, payments); err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	retryable := func(what string, err error) {
		t.Helper()
		var hub *snodra.Error
		if !snodra.IsRetryable(err) || !errors.As(err, &hub) || hub.Code != snodra.CodeHandlerError {
			t.Fatalf("%s: %v, want a retryable HANDLER_ERROR", what, err)
		}
	}

	store.fail.Store(true)
	_, err = snodra.Send[PaymentStatus](ctx, app.Commands(), authorizeOf("pay-1", "ord-1", "ada"))
	retryable("authorize", err)
	if got := payments.get("pay-1").Status; got != "UNKNOWN" {
		t.Fatalf("after a failed authorize: %s", got)
	}
	store.fail.Store(false)
	if reply, err := snodra.Send[PaymentStatus](ctx, app.Commands(), authorizeOf("pay-1", "ord-1", "ada")); err != nil ||
		reply.Status != "PENDING" {
		t.Fatalf("authorize again: %+v, %v", reply, err)
	}

	payments.settle("pay-1", "AUTHORIZED", "")
	store.fail.Store(true)
	_, err = snodra.Send[PaymentStatus](ctx, app.Commands(), CapturePayment{PaymentID: "pay-1"})
	retryable("capture", err)
	_, err = snodra.Send[PaymentStatus](ctx, app.Commands(), RefundPayment{PaymentID: "pay-1"})
	retryable("refund", err)
	status, facts := payments.facts("ord-1")
	if status != "AUTHORIZED" || len(facts) != 1 || facts[0].Type != "payments.PaymentAuthorized" {
		t.Fatalf("after a failed capture and refund: %s %+v", status, facts)
	}
	store.fail.Store(false)
	if reply, err := snodra.Send[PaymentStatus](ctx, app.Commands(), CapturePayment{PaymentID: "pay-1"}); err != nil ||
		reply.Status != "CAPTURED" {
		t.Fatalf("capture again: %+v, %v", reply, err)
	}
}
