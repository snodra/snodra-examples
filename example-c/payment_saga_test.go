package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	snodra "github.com/snodra/snodra-messaging-go"
)

// fakeGateway is the partner as payment gateway: it accepts every job (or, with crash set, breaks the connection
// once the job is in) and answers DONE for every job once done is set.
type fakeGateway struct {
	server *httptest.Server
	done   atomic.Bool
	crash  bool
	polls  atomic.Int64
}

func newFakeGateway(t *testing.T, done, crash bool) *fakeGateway {
	t.Helper()
	g := &fakeGateway{crash: crash}
	g.done.Store(done)
	jobs := make(chan map[string]string, 1)
	jobs <- map[string]string{}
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
			names := <-jobs
			names[job.JobID] = job.Name
			jobs <- names
			_, _ = io.WriteString(w, `{"status":"ACCEPTED","duplicate":false}`)
		case r.Method == http.MethodGet && strings.HasPrefix(r.URL.Path, "/jobs/"):
			g.polls.Add(1)
			id := strings.TrimPrefix(r.URL.Path, "/jobs/")
			names := <-jobs
			name, known := names[id]
			jobs <- names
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

// sagaApp is a started app on the in-memory stores with the payments, the gateway adapters and the saga; it never
// reaches a hub (its own commands are answered in-process).
func sagaApp(t *testing.T, gateway *fakeGateway) (*snodra.App, *Payments, *snodra.MemoryEventStore, *snodra.MemoryMessageStore) {
	t.Helper()
	store := snodra.NewMemoryMessageStore()
	events := snodra.NewMemoryEventStore()
	app, err := snodra.New(
		snodra.Service("example-c"),
		snodra.Hubs("127.0.0.1:1"),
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
	if err := registerGateway(app, newPartner(gateway.server.URL)); err != nil {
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
	reply, err := snodra.Send[PaymentStatus](context.Background(), app,
		AuthorizePayment{PaymentID: "pay-ord-1", OrderID: "ord-1", Customer: customer, Amount: 20})
	if err != nil || reply.Status != "PENDING" {
		t.Fatalf("authorize: %+v, %v", reply, err)
	}
	return reply.PaymentID
}

func TestAnAnsweredPaymentIsAuthorized(t *testing.T) {
	app, payments, events, _ := sagaApp(t, newFakeGateway(t, true, false))
	id := authorize(t, app, "webhook-ada")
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

func TestADeclinedCustomerIsDeclined(t *testing.T) {
	app, payments, events, _ := sagaApp(t, newFakeGateway(t, true, false))
	id := authorize(t, app, "declined-ada")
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
	refunded, err := snodra.Send[PaymentStatus](context.Background(), app, RefundPayment{PaymentID: id})
	if err != nil || refunded.Status != "REFUNDED" {
		t.Fatalf("refund: %+v, %v", refunded, err)
	}
	gateway.done.Store(true)
	waitFor(t, 15*time.Second, "the saga ended", func() bool {
		live, err := store.Sagas().Sagas.FindLive(context.Background(), paymentSaga, "paymentId", id)
		return err == nil && len(live) == 0
	})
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
