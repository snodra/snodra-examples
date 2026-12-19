package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	snodra "github.com/snodra/snodra-messaging-go"
	"github.com/snodra/snodra-messaging-go/snodratest"
)

// fakeGateway is the partner as payment gateway: it accepts every job (or, with crash set, breaks the connection
// once the job is in) and answers DONE for every job once done is set.
type fakeGateway struct {
	server *httptest.Server
	done   atomic.Bool
	crash  bool
	polls  atomic.Int64
	mu     sync.Mutex
	names  map[string]string
}

func newFakeGateway(t *testing.T, done, crash bool) *fakeGateway {
	t.Helper()
	g := &fakeGateway{crash: crash, names: map[string]string{}}
	g.done.Store(done)
	g.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.Method == http.MethodPost && r.URL.Path == "/jobs":
			var job struct{ JobID, Name string }
			_ = json.NewDecoder(r.Body).Decode(&job)
			if g.crash {
				if conn, _, err := w.(http.Hijacker).Hijack(); err == nil {
					_ = conn.Close()
				}
				return
			}
			g.mu.Lock()
			g.names[job.JobID] = job.Name
			g.mu.Unlock()
			_, _ = io.WriteString(w, `{"status":"ACCEPTED","duplicate":false}`)
		case r.Method == http.MethodGet && strings.HasPrefix(r.URL.Path, "/jobs/"):
			g.polls.Add(1)
			id := strings.TrimPrefix(r.URL.Path, "/jobs/")
			g.mu.Lock()
			name, known := g.names[id]
			g.mu.Unlock()
			if !known {
				w.WriteHeader(http.StatusNotFound)
				return
			}
			status := "PENDING"
			if g.done.Load() {
				status = "DONE"
			}
			_ = json.NewEncoder(w).Encode(map[string]string{"jobId": id, "name": name, "status": status})
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	t.Cleanup(g.server.Close)
	return g
}

// submitted reports whether the gateway received the job jobID.
func (g *fakeGateway) submitted(jobID string) bool {
	g.mu.Lock()
	defer g.mu.Unlock()
	_, ok := g.names[jobID]
	return ok
}

// sagaApp is a started app on the in-memory stores with the payments, the gateway adapters and the saga; it never
// reaches a hub (its own commands are answered in-process).
func sagaApp(t *testing.T, gateway *fakeGateway) (*snodra.App, *Payments, *snodra.MemoryEventStore, *snodra.MemoryMessageStore) {
	t.Helper()
	store := snodra.NewMemoryMessageStore()
	events := snodra.NewMemoryEventStore()
	app, err := snodra.New(
		snodra.ServiceName("example-c"),
		snodra.HubAddress("127.0.0.1:1"),
		snodra.WithStore(store),
		snodra.WithEventStore(events),
	)
	if err != nil {
		t.Fatal(err)
	}
	payments := newPayments()
	if err := registerPayments(app, payments); err != nil {
		t.Fatal(err)
	}
	if err := registerGateway(app, newPartner(gateway.server.URL, testReplyWebhook, testReplyTopic)); err != nil {
		t.Fatal(err)
	}
	if err := registerPaymentSaga(app, payments); err != nil {
		t.Fatal(err)
	}
	if err := app.Start(context.Background()); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = app.Shutdown(ctx)
	})
	return app, payments, events, store
}

// published is the payloads of the events of type typ in the event store.
func published(events *snodra.MemoryEventStore, typ string) []json.RawMessage {
	var payloads []json.RawMessage
	for _, d := range events.Events(snodra.DefaultEventsSource) {
		if d.Headers[snodra.HeaderType] == typ {
			payloads = append(payloads, d.Payload)
		}
	}
	return payloads
}

// waitFor polls check every 100 ms until it is true or within has passed.
func waitFor(t *testing.T, within time.Duration, what string, check func() bool) {
	t.Helper()
	deadline := time.Now().Add(within)
	for !check() {
		if time.Now().After(deadline) {
			t.Fatalf("not within %v: %s", within, what)
		}
		time.Sleep(100 * time.Millisecond)
	}
}

func authorize(t *testing.T, app *snodra.App, customer string) string {
	t.Helper()
	reply, err := snodra.Send[PaymentStatus](context.Background(), app.Commands(),
		AuthorizePayment{PaymentID: "pay-ord-1", OrderID: "ord-1", Customer: customer, Amount: 20})
	if err != nil || reply.Status != "PENDING" {
		t.Fatalf("authorize: %+v, %v", reply, err)
	}
	return reply.PaymentID
}

// deliverWebhook posts the partner's notification of the job jobID to the service's webhook, signed with the shared
// secret, as fake-partner does.
func deliverWebhook(t *testing.T, s *server, deliveryID, jobID, name string) {
	t.Helper()
	body := []byte(fmt.Sprintf(`{"deliveryId":%q,"jobId":%q,"name":%q}`, deliveryID, jobID, name))
	if status := postWebhook(t, s, body, signed(testWebhookSecret, body)); status != http.StatusOK {
		t.Fatalf("the webhook answered %d, want 200", status)
	}
}

// A poll- job is answered by the saga's own polls (contracts/partner.md, "The saga's side").
func TestAnAnsweredPaymentIsAuthorized(t *testing.T) {
	app, payments, events, _ := sagaApp(t, newFakeGateway(t, true, false))
	id := authorize(t, app, "poll-ada")
	waitFor(t, 15*time.Second, "payments.PaymentAuthorized published", func() bool {
		return len(published(events, "payments.PaymentAuthorized")) > 0
	})
	if got := payments.get(id); got.Status != "AUTHORIZED" || got.Reason != "" {
		t.Errorf("%+v", got)
	}
	var event PaymentAuthorized
	if err := json.Unmarshal(published(events, "payments.PaymentAuthorized")[0], &event); err != nil {
		t.Fatal(err)
	}
	if event.PaymentID != id || event.OrderID != "ord-1" || event.Amount != 20 {
		t.Errorf("%+v", event)
	}
	// The saga ended: later polls (one may still be on its way) publish nothing more of it.
	time.Sleep(3 * time.Second)
	if n := len(published(events, "payments.PaymentAuthorized")); n != 1 {
		t.Errorf("%d PaymentAuthorized, want 1", n)
	}
	if n := len(published(events, "payments.PaymentDeclined")); n != 0 {
		t.Errorf("%d PaymentDeclined", n)
	}
}

// The saga schedules its first poll only for a poll- customer: the fixture advances the clock past pollEvery, so an
// incorrectly scheduled poll would dispatch PollGateway. This checks the live saga's definition, not a poll count that
// a fast webhook could hide.
func TestThePaymentSagaSchedulesAPollOnlyForAPollCustomer(t *testing.T) {
	requested := func(customer string) PaymentRequested {
		return PaymentRequested{PaymentID: "pay-1", OrderID: "ord-1", Customer: customer, Amount: 20}
	}
	submit := SubmitToGateway{JobID: "pay-1", Customer: "webhook-ada"}
	for _, tc := range []struct {
		name      string
		customer  string
		submitted SubmitToGateway
		polls     bool
	}{
		{"webhook-", "webhook-ada", submit, false},
		{"topic-", "topic-ada", SubmitToGateway{JobID: "pay-1", Customer: "topic-ada"}, false},
		{"plain", "ada", SubmitToGateway{JobID: "pay-1", Customer: "ada"}, false},
		{"poll-", "poll-ada", SubmitToGateway{JobID: "pay-1", Customer: "poll-ada"}, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			fixture := snodratest.NewSagaFixture(t, paymentSaga, paymentSagaDefinition(newPayments()))
			fixture.WhenEvent(requested(tc.customer))
			fixture.ExpectDispatchedCommands(tc.submitted)
			fixture.WhenTimeElapses(pollEvery)
			if tc.polls {
				fixture.ExpectDispatchedCommands(tc.submitted, PollGateway{JobID: "pay-1", Attempt: 1})
			} else {
				fixture.ExpectDispatchedCommands(tc.submitted)
			}
		})
	}
}

// The pure saga branches need no app: the library's fixture drives the definition and the in-memory payments.
func TestThePaymentSagaAuthorizesOrDeclinesAWebhookAnswer(t *testing.T) {
	for _, tc := range []struct {
		name     string
		customer string
		status   string
		reason   string
	}{
		{"authorized", "webhook-ada", statusAuthorized, ""},
		{"declined", "declined-ada", statusDeclined, reasonDeclined},
	} {
		t.Run(tc.name, func(t *testing.T) {
			payments := newPayments()
			payments.authorize(authorizeOf("pay-1", "ord-1", tc.customer))
			fixture := snodratest.NewSagaFixture(t, paymentSaga, paymentSagaDefinition(payments))
			fixture.WhenEvent(PaymentRequested{PaymentID: "pay-1", OrderID: "ord-1", Customer: tc.customer, Amount: 20})
			fixture.ExpectDispatchedCommands(SubmitToGateway{JobID: "pay-1", Customer: tc.customer})
			fixture.WhenEvent(GatewayAnswered{PaymentID: "pay-1", Customer: tc.customer})
			fixture.ExpectSagaEnded()
			if got := payments.get("pay-1"); got.Status != tc.status || got.Reason != tc.reason {
				t.Errorf("%+v", got)
			}
		})
	}
}

// A webhook- job is not polled: the partner's webhook hands the saga its answer (contracts/partner.md, "The webhook").
func TestAWebhookAnswerAuthorizesWithoutAPoll(t *testing.T) {
	gateway := newFakeGateway(t, false, false)
	app, payments, events, _ := sagaApp(t, gateway)
	id := authorize(t, app, "webhook-ada")
	waitFor(t, 15*time.Second, "the gateway received the job", func() bool { return gateway.submitted(id) })
	// Let the first poll interval pass before the webhook ends the saga: a poll the saga wrongly scheduled would run
	// and be counted, instead of being hidden by an answer that arrives first.
	time.Sleep(pollEvery + 500*time.Millisecond)
	if n := gateway.polls.Load(); n != 0 {
		t.Fatalf("%d polls of a webhook- job before its webhook answer, want none", n)
	}
	deliverWebhook(t, &server{settings: Settings{Service: "example-c", PartnerWebhookSecret: testWebhookSecret}, app: app},
		"printed-"+id+"-saga-1:0", id, "webhook-ada")
	waitFor(t, 15*time.Second, "payments.PaymentAuthorized published", func() bool {
		return len(published(events, "payments.PaymentAuthorized")) > 0
	})
	if got := payments.get(id); got.Status != statusAuthorized {
		t.Errorf("%+v", got)
	}
	time.Sleep(3 * time.Second)
	if n := gateway.polls.Load(); n != 0 {
		t.Errorf("%d polls of a webhook- job, want none", n)
	}
	if n := len(published(events, "payments.PaymentAuthorized")); n != 1 {
		t.Errorf("%d PaymentAuthorized, want 1", n)
	}
}

func TestADeclinedCustomerIsDeclined(t *testing.T) {
	gateway := newFakeGateway(t, false, false)
	app, payments, events, _ := sagaApp(t, gateway)
	id := authorize(t, app, "declined-ada")
	waitFor(t, 15*time.Second, "the gateway received the job", func() bool { return gateway.submitted(id) })
	deliverWebhook(t, &server{settings: Settings{Service: "example-c", PartnerWebhookSecret: testWebhookSecret}, app: app},
		"printed-"+id+"-saga-1:0", id, "declined-ada")
	waitFor(t, 15*time.Second, "payments.PaymentDeclined published", func() bool {
		return len(published(events, "payments.PaymentDeclined")) > 0
	})
	if got := payments.get(id); got.Status != "DECLINED" || got.Reason != "DECLINED" {
		t.Errorf("%+v", got)
	}
	var event PaymentDeclined
	if err := json.Unmarshal(published(events, "payments.PaymentDeclined")[0], &event); err != nil {
		t.Fatal(err)
	}
	if event.Reason != "DECLINED" || event.OrderID != "ord-1" {
		t.Errorf("%+v", event)
	}
}

func TestARefundEndsTheSagaAndNothingIsPublishedLater(t *testing.T) {
	gateway := newFakeGateway(t, false, false)
	app, payments, events, store := sagaApp(t, gateway)
	id := authorize(t, app, "poll-ada")
	waitFor(t, 15*time.Second, "a first poll", func() bool { return gateway.polls.Load() > 0 })
	refunded, err := snodra.Send[PaymentStatus](context.Background(), app.Commands(), RefundPayment{PaymentID: id})
	if err != nil || refunded.Status != "REFUNDED" {
		t.Fatalf("refund: %+v, %v", refunded, err)
	}
	// The gateway stays silent and the timeout is 30 s away: only payments.PaymentRefunded can end the saga now.
	waitFor(t, 5*time.Second, "the saga ended by the refund", func() bool {
		live, err := store.Sagas().Sagas.FindLive(context.Background(), paymentSaga, "paymentId", id)
		return err == nil && len(live) == 0
	})
	gateway.done.Store(true)
	time.Sleep(3 * time.Second) // a poll already on its way finds DONE: its GatewayAnswered meets no saga
	if n := len(published(events, "payments.PaymentAuthorized")); n != 0 {
		t.Errorf("%d PaymentAuthorized after the refund", n)
	}
	if n := len(published(events, "payments.PaymentDeclined")); n != 0 {
		t.Errorf("%d PaymentDeclined after the refund", n)
	}
	if got := payments.get(id).Status; got != "REFUNDED" {
		t.Errorf("status %s", got)
	}
}

// Two outcomes of one saga race: the timeout's decline is set in memory first (its transaction not committed yet),
// then the gateway's answer meets it. The answer's handling fails, and nothing changes.
func TestAnAnswerThatMeetsTheTimeoutsOutcomeFails(t *testing.T) {
	payments := newPayments()
	payments.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	h := paymentSagaHandlers{payments: payments}
	state := &PaymentSagaState{PaymentID: "pay-1", OrderID: "ord-1", Customer: "ada", Amount: 20}
	if _, ok, err := payments.settle("pay-1", statusDeclined, reasonTimeout); !ok || err != nil {
		t.Fatalf("the timeout's outcome: %t, %v", ok, err)
	}
	err := h.answered(context.Background(), nil, state, GatewayAnswered{PaymentID: "pay-1", Customer: "ada"})
	if !errors.Is(err, errOutcomeTaken) {
		t.Fatalf("the answer: %v, want errOutcomeTaken", err)
	}
	status, facts := payments.facts("ord-1")
	if got := payments.get("pay-1"); status != "DECLINED" || got.Reason != reasonTimeout || len(facts) != 1 ||
		facts[0].Type != "payments.PaymentDeclined" {
		t.Errorf("%+v %+v", got, facts)
	}
}

// The mirror: the answer's authorization is set first, then the timeout meets it.
func TestATimeoutThatMeetsTheAnswersOutcomeFails(t *testing.T) {
	payments := newPayments()
	payments.authorize(authorizeOf("pay-1", "ord-1", "ada"))
	h := paymentSagaHandlers{payments: payments}
	state := &PaymentSagaState{PaymentID: "pay-1", OrderID: "ord-1", Customer: "ada", Amount: 20}
	if _, ok, err := payments.settle("pay-1", statusAuthorized, ""); !ok || err != nil {
		t.Fatalf("the answer's outcome: %t, %v", ok, err)
	}
	if err := h.timedOut(context.Background(), nil, state, nil); !errors.Is(err, errOutcomeTaken) {
		t.Fatalf("the timeout: %v, want errOutcomeTaken", err)
	}
	status, facts := payments.facts("ord-1")
	if status != "AUTHORIZED" || len(facts) != 1 || facts[0].Type != "payments.PaymentAuthorized" {
		t.Errorf("%s %+v", status, facts)
	}
}

func TestAnUnknownOutcomeDeclinesThePayment(t *testing.T) {
	app, payments, events, _ := sagaApp(t, newFakeGateway(t, false, true))
	id := authorize(t, app, "crash-ada")
	waitFor(t, 15*time.Second, "payments.PaymentDeclined published", func() bool {
		return len(published(events, "payments.PaymentDeclined")) > 0
	})
	if got := payments.get(id); got.Status != "DECLINED" || got.Reason != "UNKNOWN_OUTCOME" {
		t.Errorf("%+v", got)
	}
}
