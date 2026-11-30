package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
)

// fakeHub answers the hub's dead-letter routes of example-c from fixed letters, and records the calls.
type fakeHub struct {
	mu      sync.Mutex
	calls   []string
	auth    []string
	letters map[string][]map[string]any // per processor
	retry   map[string]struct {
		status int
		result string
		detail string
	}
}

func (f *fakeHub) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	f.calls = append(f.calls, r.Method+" "+r.URL.EscapedPath()+"?"+r.URL.RawQuery)
	f.auth = append(f.auth, r.Header.Get("Authorization"))
	f.mu.Unlock()
	const prefix = "/api/v1/services/example-c/processors/"
	rest, ok := strings.CutPrefix(r.URL.Path, prefix)
	if !ok {
		http.Error(w, `{"error":"unknown service"}`, http.StatusNotFound)
		return
	}
	processor, route, _ := strings.Cut(rest, "/")
	letters, known := f.letters[processor]
	if !known {
		w.WriteHeader(http.StatusNotFound)
		_, _ = w.Write([]byte(`{"error":"no live instance reports the processor"}`))
		return
	}
	reply := func(status int, body any) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_ = json.NewEncoder(w).Encode(body)
	}
	switch {
	case r.Method == http.MethodGet && route == "dead-letters":
		n := len(letters)
		if limit := r.URL.Query().Get("limit"); limit == "1" && n > 1 {
			n = 1
		}
		reply(200, map[string]any{"service": "example-c", "processor": processor, "instanceId": "i-1",
			"total": len(letters), "letters": letters[:n]})
	case r.Method == http.MethodPost && route == "dead-letters/retry-all":
		reply(200, map[string]any{"instanceId": "i-1", "retried": 1, "failed": 2, "blocked": 3, "skipped": 4})
	case r.Method == http.MethodPost && strings.HasSuffix(route, "/retry"):
		id := strings.TrimSuffix(strings.TrimPrefix(route, "dead-letters/"), "/retry")
		answer, ok := f.retry[id]
		if !ok {
			reply(404, map[string]any{"letterId": id, "result": "NotFound", "detail": ""})
			return
		}
		reply(answer.status, map[string]any{"letterId": id, "result": answer.result, "detail": answer.detail})
	case r.Method == http.MethodDelete && strings.HasPrefix(route, "dead-letters/"):
		id := strings.TrimPrefix(route, "dead-letters/")
		for _, l := range letters {
			if l["id"] == id {
				reply(200, map[string]any{"letterId": id, "discarded": true})
				return
			}
		}
		reply(404, map[string]any{"error": "the instance refused: no such letter",
			"answer": map[string]any{"result": "refused", "code": "NOT_FOUND"}})
	default:
		reply(400, map[string]any{"error": "unexpected " + r.Method + " " + route})
	}
}

func newFakeHub() *fakeHub {
	return &fakeHub{
		letters: map[string][]map[string]any{
			"audit": {
				{"id": "audit:snodra.events:0:42", "processor": "audit", "source": "snodra.events", "segment": "0",
					"position": "42", "key": "k2", "eventId": "e-1", "eventType": "examples.AuditNote",
					"reason": "HANDLER_FAILED", "errorType": "HandlerError", "errorMessage": "the note fail-1 fails on purpose",
					"blockedBy": "", "attempts": 5, "parkedAtMs": 2000, "lastAttemptAtMs": 2000},
				{"id": "audit:snodra.events:0:43", "processor": "audit", "source": "snodra.events", "segment": "0",
					"position": "43", "key": "k2", "eventId": "e-2", "eventType": "examples.AuditNote",
					"reason": "SEQUENCED", "errorType": "Sequenced", "errorMessage": "behind audit:snodra.events:0:42",
					"blockedBy": "audit:snodra.events:0:42", "attempts": 0, "parkedAtMs": 3000, "lastAttemptAtMs": 3000},
			},
			"default": {
				{"id": "default:snodra.events:1:7", "processor": "default", "source": "snodra.events", "segment": "1",
					"position": "7", "key": "", "eventId": "", "eventType": "", "reason": "INVALID",
					"errorType": "Invalid", "errorMessage": "no type header", "blockedBy": "", "attempts": 0,
					"parkedAtMs": 1000, "lastAttemptAtMs": 1000},
			},
		},
		retry: map[string]struct {
			status int
			result string
			detail string
		}{
			"audit:snodra.events:0:42":  {200, "Failed", "HandlerError: the note fail-1 fails on purpose"},
			"audit:snodra.events:0:43":  {409, "Blocked", "audit:snodra.events:0:42"},
			"audit:snodra.events:0:44":  {200, "Retried", ""},
			"default:snodra.events:1:7": {409, "NotRetriable", ""},
		},
	}
}

// control is a hubControl of example-c on hub, with the write token in a file of its own.
func control(t *testing.T, urls ...string) *hubControl {
	t.Helper()
	token := filepath.Join(t.TempDir(), "dashboard-write.token")
	if err := os.WriteFile(token, []byte("secret-token\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	return newHubControl(urls, token, "example-c")
}

func asJSON(t *testing.T, v any) string {
	t.Helper()
	data, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func apiCode(err error) string {
	var api *apiError
	if errors.As(err, &api) {
		return api.Code
	}
	return ""
}

func TestDeadLettersAreListedAsTheContractShowsThem(t *testing.T) {
	hub := newFakeHub()
	server := httptest.NewServer(hub)
	defer server.Close()
	c := control(t, server.URL)
	ctx := context.Background()

	letters, err := c.list(ctx, "audit", 100)
	if err != nil {
		t.Fatal(err)
	}
	want := `[{"id":"audit:snodra.events:0:42","processor":"audit","key":"k2","eventType":"examples.AuditNote",` +
		`"reason":"HANDLER_FAILED","attempts":5,"error":"HandlerError: the note fail-1 fails on purpose","blockedBy":null},` +
		`{"id":"audit:snodra.events:0:43","processor":"audit","key":"k2","eventType":"examples.AuditNote",` +
		`"reason":"SEQUENCED","attempts":0,"error":"Sequenced: behind audit:snodra.events:0:42",` +
		`"blockedBy":"audit:snodra.events:0:42"}]`
	if got := asJSON(t, letters); got != want {
		t.Errorf("letters\n got %s\nwant %s", got, want)
	}

	// Every processor's when none is given, oldest first, at most limit; a letter without key or type has null.
	all, err := c.list(ctx, "", 2)
	if err != nil {
		t.Fatal(err)
	}
	if len(all) != 2 || all[0].ID != "default:snodra.events:1:7" || all[1].ID != "audit:snodra.events:0:42" {
		t.Errorf("all %s", asJSON(t, all))
	}
	if all[0].Key != nil || all[0].EventType != nil {
		t.Errorf("a letter without key or type: %s", asJSON(t, all[0]))
	}

	// The hub reads at most 100 letters at a time; a larger limit asks for 100.
	if _, err := c.list(ctx, "audit", 1000); err != nil {
		t.Fatal(err)
	}
	last := hub.calls[len(hub.calls)-1]
	if last != "GET /api/v1/services/example-c/processors/audit/dead-letters?limit=100" {
		t.Errorf("last call %s", last)
	}
	for _, auth := range hub.auth {
		if auth != "Bearer secret-token" {
			t.Errorf("authorization %q, want the token file's content", auth)
		}
	}
}

func TestDeadLettersAreCountedPerProcessorOrForAll(t *testing.T) {
	server := httptest.NewServer(newFakeHub())
	defer server.Close()
	c := control(t, server.URL)
	ctx := context.Background()
	if n, err := c.count(ctx, "audit"); err != nil || n != 2 {
		t.Errorf("audit: %d, %v", n, err)
	}
	if n, err := c.count(ctx, ""); err != nil || n != 3 {
		t.Errorf("all: %d, %v", n, err)
	}
}

func TestAnUnknownProcessorIsABadRequest(t *testing.T) {
	hub := newFakeHub()
	server := httptest.NewServer(hub)
	defer server.Close()
	c := control(t, server.URL)
	ctx := context.Background()
	_, err := c.list(ctx, "orders", 10)
	if apiCode(err) != "BAD_REQUEST" {
		t.Errorf("list: %v", err)
	}
	_, err = c.count(ctx, "orders")
	if apiCode(err) != "BAD_REQUEST" {
		t.Errorf("count: %v", err)
	}
	_, err = c.retryAll(ctx, "orders")
	if apiCode(err) != "BAD_REQUEST" {
		t.Errorf("retry-all: %v", err)
	}
	if len(hub.calls) != 0 {
		t.Errorf("the hub was asked: %v", hub.calls)
	}
}

func TestARetryAlwaysAnswersItsResult(t *testing.T) {
	hub := newFakeHub()
	server := httptest.NewServer(hub)
	defer server.Close()
	c := control(t, server.URL)
	ctx := context.Background()
	cases := map[string]string{
		"audit:snodra.events:0:42":  `{"result":"Failed","detail":"HandlerError: the note fail-1 fails on purpose"}`,
		"audit:snodra.events:0:43":  `{"result":"Blocked","detail":"audit:snodra.events:0:42"}`,
		"audit:snodra.events:0:44":  `{"result":"Retried","detail":null}`,
		"default:snodra.events:1:7": `{"result":"NotRetriable","detail":null}`,
		"audit:snodra.events:0:99":  `{"result":"NotFound","detail":null}`,
		"orders:snodra.events:0:1":  `{"result":"NotFound","detail":null}`, // not a processor of this service
		"nonsense":                  `{"result":"NotFound","detail":null}`,
	}
	for id, want := range cases {
		result, err := c.retry(ctx, id)
		if err != nil {
			t.Errorf("%s: %v", id, err)
			continue
		}
		if got := asJSON(t, result); got != want {
			t.Errorf("%s: %s, want %s", id, got, want)
		}
	}
	for _, call := range hub.calls {
		if strings.Contains(call, "orders") || strings.Contains(call, "nonsense") {
			t.Errorf("the hub was asked about a letter that cannot be this service's: %s", call)
		}
	}
}

func TestRetryAllAnswersTheCounts(t *testing.T) {
	server := httptest.NewServer(newFakeHub())
	defer server.Close()
	result, err := control(t, server.URL).retryAll(context.Background(), "audit")
	if err != nil {
		t.Fatal(err)
	}
	if got := asJSON(t, result); got != `{"retried":1,"failed":2,"blocked":3,"skipped":4}` {
		t.Errorf("retry-all %s", got)
	}
}

func TestADiscardFindsTheLetterOrNot(t *testing.T) {
	server := httptest.NewServer(newFakeHub())
	defer server.Close()
	c := control(t, server.URL)
	ctx := context.Background()
	if found, err := c.discard(ctx, "audit:snodra.events:0:42"); err != nil || !found {
		t.Errorf("a letter that exists: %v, %v", found, err)
	}
	if found, err := c.discard(ctx, "audit:snodra.events:0:99"); err != nil || found {
		t.Errorf("a letter that does not: %v, %v", found, err)
	}
	if found, err := c.discard(ctx, "orders:snodra.events:0:1"); err != nil || found {
		t.Errorf("another processor's letter: %v, %v", found, err)
	}
}

func TestTheSecondHubAnswersWhenTheFirstIsDown(t *testing.T) {
	down := httptest.NewServer(http.NotFoundHandler())
	down.Close()
	server := httptest.NewServer(newFakeHub())
	defer server.Close()
	n, err := control(t, down.URL, server.URL).count(context.Background(), "audit")
	if err != nil || n != 2 {
		t.Errorf("count %d, %v", n, err)
	}
	_, err = control(t, down.URL).count(context.Background(), "audit")
	if apiCode(err) != "UNAVAILABLE" {
		t.Errorf("no hub: %v", err)
	}
}

func TestAHubRefusalIsAnError(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusForbidden)
		_, _ = w.Write([]byte(`{"error":"controls are disabled"}`))
	}))
	defer server.Close()
	_, err := control(t, server.URL).retryAll(context.Background(), "audit")
	var api *apiError
	if !errors.As(err, &api) || api.Status != http.StatusForbidden || api.Code != "PERMISSION_DENIED" ||
		!strings.Contains(api.Message, "controls are disabled") {
		t.Errorf("refusal: %v", err)
	}
}
