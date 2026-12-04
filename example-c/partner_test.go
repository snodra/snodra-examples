package main

import (
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"reflect"
	"testing"

	snodra "github.com/snodra/snodra-messaging-go"
)

const (
	testWebhookSecret = "test-partner-webhook-secret"
	testReplyWebhook  = "http://example-c:8080/partner/webhook"
	testReplyTopic    = "partner.example-c.events"
)

// partnerAnswering is a partner whose every answer is status (and body).
func partnerAnswering(t *testing.T, status int, body string) *Partner {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(status)
		_, _ = io.WriteString(w, body)
	}))
	t.Cleanup(server.Close)
	return newPartner(server.URL, testReplyWebhook, testReplyTopic)
}

func TestSubmitSendsTheIdempotencyKeyAndTheReplyTargets(t *testing.T) {
	var (
		method, path, key, contentType string
		body                           map[string]any
	)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		method, path, key, contentType = r.Method, r.URL.Path, r.Header.Get("Idempotency-Key"), r.Header.Get("Content-Type")
		_ = json.NewDecoder(r.Body).Decode(&body)
		_, _ = io.WriteString(w, `{"jobId":"pay-ord-1","status":"ACCEPTED","duplicate":false}`)
	}))
	defer server.Close()

	err := newPartner(server.URL+"/", testReplyWebhook, testReplyTopic).Submit(context.Background(), "pay-ord-1", "webhook-ada", "saga-1:0")
	if err != nil {
		t.Fatal(err)
	}
	if method != http.MethodPost || path != "/jobs" || key != "saga-1:0" || contentType != "application/json" {
		t.Errorf("%s %s, key %q, content type %q", method, path, key, contentType)
	}
	if want := map[string]any{"jobId": "pay-ord-1", "name": "webhook-ada", "replyWebhook": testReplyWebhook,
		"replyTopic": testReplyTopic}; !reflect.DeepEqual(body, want) {
		t.Errorf("body %v, want exactly %v", body, want)
	}
}

func TestA503AndA429AreRetryable(t *testing.T) {
	for _, status := range []int{http.StatusServiceUnavailable, http.StatusTooManyRequests, http.StatusInternalServerError} {
		err := partnerAnswering(t, status, "busy").Submit(context.Background(), "pay-1", "ada", "k")
		if !snodra.IsRetryable(err) {
			t.Errorf("%d: %v is not retryable", status, err)
		}
	}
}

func TestA400IsPermanent(t *testing.T) {
	err := partnerAnswering(t, http.StatusBadRequest, "no job").Submit(context.Background(), "pay-1", "ada", "k")
	if err == nil || snodra.IsRetryable(err) || snodra.IsUnknownOutcome(err) {
		t.Errorf("%v: want a plain error", err)
	}
}

func TestAConnectionBrokenAfterTheRequestIsAnUnknownOutcome(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.ReadAll(r.Body)
		conn, _, err := w.(http.Hijacker).Hijack()
		if err == nil {
			_ = conn.Close()
		}
	}))
	defer server.Close()
	err := newPartner(server.URL, testReplyWebhook, testReplyTopic).Submit(context.Background(), "pay-1", "crash-ada", "k")
	if !snodra.IsUnknownOutcome(err) {
		t.Errorf("%v: want the unknown-outcome marker", err)
	}
}

func TestAnUnreachablePartnerIsRetryable(t *testing.T) {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	address := listener.Addr().String()
	_ = listener.Close() // nothing listens there any more
	partner := newPartner("http://"+address, testReplyWebhook, testReplyTopic)
	if err := partner.Submit(context.Background(), "pay-1", "ada", "k"); !snodra.IsRetryable(err) {
		t.Errorf("submit: %v is not retryable", err)
	}
	if _, _, err := partner.Status(context.Background(), "pay-1"); !snodra.IsRetryable(err) {
		t.Errorf("status: %v is not retryable", err)
	}
}

func TestStatusDoneAndNotFound(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/jobs/pay-done":
			_, _ = io.WriteString(w, `{"jobId":"pay-done","name":"webhook-ada","status":"DONE"}`)
		case "/jobs/pay-pending":
			_, _ = io.WriteString(w, `{"jobId":"pay-pending","name":"poll-ada","status":"PENDING"}`)
		case "/jobs/pay-broken":
			w.WriteHeader(http.StatusBadGateway)
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()
	partner := newPartner(server.URL, testReplyWebhook, testReplyTopic)
	ctx := context.Background()

	job, found, err := partner.Status(ctx, "pay-done")
	if err != nil || !found || !job.done() || job.Name != "webhook-ada" {
		t.Errorf("done: %+v %t %v", job, found, err)
	}
	job, found, err = partner.Status(ctx, "pay-pending")
	if err != nil || !found || job.done() {
		t.Errorf("pending: %+v %t %v", job, found, err)
	}
	if _, found, err = partner.Status(ctx, "pay-nobody"); err != nil || found {
		t.Errorf("unknown: %t %v", found, err)
	}
	if _, _, err = partner.Status(ctx, "pay-broken"); !snodra.IsRetryable(err) {
		t.Errorf("a 502: %v is not retryable", err)
	}
}
