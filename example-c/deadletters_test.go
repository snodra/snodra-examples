package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"sort"
	"sync"
	"testing"
	"time"

	snodra "github.com/snodra/snodra-messaging-go"
)

// fakeLetters is the library's dead-letter administration, with fixed letters and outcomes, and the calls it saw.
type fakeLetters struct {
	mu        sync.Mutex
	calls     []string
	all       []snodra.DeadLetter
	retries   map[string]snodra.RetryResult
	retried   snodra.RetryAllResult
	discarded map[string]bool
	listErr   error
}

func (f *fakeLetters) filtered(processor string) []snodra.DeadLetter {
	var letters []snodra.DeadLetter
	for _, l := range f.all {
		if processor == "" || l.Processor == processor {
			letters = append(letters, l)
		}
	}
	sort.SliceStable(letters, func(i, j int) bool {
		if letters[i].ParkedAt.Equal(letters[j].ParkedAt) {
			return letters[i].ID < letters[j].ID
		}
		return letters[i].ParkedAt.Before(letters[j].ParkedAt)
	})
	return letters
}

func (f *fakeLetters) List(_ context.Context, processor string, limit int) ([]snodra.DeadLetter, error) {
	f.mu.Lock()
	f.calls = append(f.calls, fmt.Sprintf("list %q %d", processor, limit))
	f.mu.Unlock()
	if f.listErr != nil {
		return nil, f.listErr
	}
	letters := f.filtered(processor)
	if len(letters) > limit {
		letters = letters[:limit]
	}
	return letters, nil
}

func (f *fakeLetters) Count(_ context.Context, processor string) (int64, error) {
	f.mu.Lock()
	f.calls = append(f.calls, fmt.Sprintf("count %q", processor))
	f.mu.Unlock()
	return int64(len(f.filtered(processor))), nil
}

func (f *fakeLetters) Retry(_ context.Context, id string) (snodra.RetryResult, error) {
	f.mu.Lock()
	f.calls = append(f.calls, "retry "+id)
	f.mu.Unlock()
	if result, ok := f.retries[id]; ok {
		return result, nil
	}
	return snodra.RetryResult{Outcome: snodra.RetryNotFound}, nil
}

func (f *fakeLetters) RetryAll(_ context.Context, processor string) (snodra.RetryAllResult, error) {
	f.mu.Lock()
	f.calls = append(f.calls, "retryAll "+processor)
	f.mu.Unlock()
	return f.retried, nil
}

func (f *fakeLetters) Discard(_ context.Context, id string) (bool, error) {
	f.mu.Lock()
	f.calls = append(f.calls, "discard "+id)
	f.mu.Unlock()
	return f.discarded[id], nil
}

func newFakeLetters() *fakeLetters {
	at := func(ms int64) time.Time { return time.UnixMilli(ms) }
	return &fakeLetters{
		all: []snodra.DeadLetter{
			{ID: "audit:snodra.events:0:42", Processor: "audit", Key: ptr("k2"), EventType: "examples.AuditNote",
				Reason: snodra.DeadLetterHandlerFailed, Error: snodra.NewDeadLetterError("HandlerError", "the note fail-1 fails on purpose"),
				Attempts: 5, ParkedAt: at(2000)},
			{ID: "audit:snodra.events:0:43", Processor: "audit", Key: ptr("k2"), EventType: "examples.AuditNote",
				Reason: snodra.DeadLetterSequenced, Error: snodra.NewDeadLetterError("Sequenced", "behind audit:snodra.events:0:42"),
				BlockedBy: "audit:snodra.events:0:42", ParkedAt: at(3000)},
			{ID: "default:snodra.events:1:7", Processor: "default", Reason: snodra.DeadLetterInvalid,
				Error: snodra.NewDeadLetterError("Invalid", "no type header"), ParkedAt: at(1000)},
		},
		retries: map[string]snodra.RetryResult{
			"audit:snodra.events:0:42":  {Outcome: snodra.RetryFailed, Message: "HandlerError: again"},
			"audit:snodra.events:0:43":  {Outcome: snodra.RetryBlocked, HeadID: "audit:snodra.events:0:42"},
			"audit:snodra.events:0:44":  {Outcome: snodra.RetryRetried},
			"default:snodra.events:1:7": {Outcome: snodra.RetryNotRetriable},
			"audit:snodra.events:0:45":  {Outcome: snodra.RetrySkipped, LetterVersion: 2, ConsumedVersion: 1},
		},
		retried:   snodra.RetryAllResult{Retried: 1, Failed: 2, Blocked: 3, Skipped: 4},
		discarded: map[string]bool{"audit:snodra.events:0:42": true},
	}
}

func ptr(text string) *string { return &text }

func control(letters *fakeLetters) *deadLetterControl {
	return &deadLetterControl{letters: letters}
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
	letters := newFakeLetters()
	c := control(letters)
	ctx := context.Background()

	all, err := c.list(ctx, "", 10)
	if err != nil {
		t.Fatal(err)
	}
	want := `[{"id":"default:snodra.events:1:7","processor":"default","key":null,"eventType":null,` +
		`"reason":"INVALID","attempts":0,"error":"Invalid: no type header","blockedBy":null},` +
		`{"id":"audit:snodra.events:0:42","processor":"audit","key":"k2","eventType":"examples.AuditNote",` +
		`"reason":"HANDLER_FAILED","attempts":5,"error":"HandlerError: the note fail-1 fails on purpose","blockedBy":null},` +
		`{"id":"audit:snodra.events:0:43","processor":"audit","key":"k2","eventType":"examples.AuditNote",` +
		`"reason":"SEQUENCED","attempts":0,"error":"Sequenced: behind audit:snodra.events:0:42",` +
		`"blockedBy":"audit:snodra.events:0:42"}]`
	if got := asJSON(t, all); got != want {
		t.Errorf("letters\n got %s\nwant %s", got, want)
	}
}

func TestAListLargerThanAHundredIsNotCut(t *testing.T) {
	letters := &fakeLetters{}
	for i := 0; i < 150; i++ {
		letters.all = append(letters.all, snodra.DeadLetter{
			ID: fmt.Sprintf("audit:snodra.events:0:%d", 1000+i), Processor: "audit",
			Reason: snodra.DeadLetterHandlerFailed, ParkedAt: time.UnixMilli(int64(4000 + i)),
		})
	}
	got, err := control(letters).list(context.Background(), "audit", 1000)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 150 {
		t.Errorf("%d letters, want all 150", len(got))
	}
}

func TestTheListLimitReachesTheLibrary(t *testing.T) {
	letters := newFakeLetters()
	s := &server{letters: control(letters)}
	request := httptest.NewRequest(http.MethodGet, "/audit/dead-letters?processor=audit&limit=250", nil)

	status, _, err := s.listLetters(request)
	if err != nil || status != http.StatusOK {
		t.Fatalf("%d, %v", status, err)
	}
	if got, want := letters.calls[len(letters.calls)-1], `list "audit" 250`; got != want {
		t.Errorf("last library call %q, want %q", got, want)
	}
}

func TestALibraryRefusalIsMappedThroughTheRoute(t *testing.T) {
	cases := []struct {
		err    error
		status int
		code   string
	}{
		{fmt.Errorf("%w: processor orders does not run here", snodra.ErrInvalid), http.StatusBadRequest, "BAD_REQUEST"},
		{fmt.Errorf("%w: no message store", snodra.ErrDeadLettersNotKept), http.StatusServiceUnavailable, "UNAVAILABLE"},
	}
	for _, tc := range cases {
		letters := newFakeLetters()
		letters.listErr = tc.err
		s := &server{letters: control(letters)}
		mux := http.NewServeMux()
		s.deadLetterRoutes(mux)
		request := httptest.NewRequest(http.MethodGet, "/audit/dead-letters?processor=audit", nil)
		recorder := httptest.NewRecorder()
		mux.ServeHTTP(recorder, request)

		if recorder.Code != tc.status {
			t.Errorf("%v: status %d, want %d", tc.err, recorder.Code, tc.status)
		}
		var body map[string]string
		if err := json.Unmarshal(recorder.Body.Bytes(), &body); err != nil || body["error"] != tc.code {
			t.Errorf("%v: body %s, want error %s", tc.err, recorder.Body.String(), tc.code)
		}
	}
}

func TestDeadLettersAreCountedPerProcessorOrForAll(t *testing.T) {
	letters := newFakeLetters()
	c := control(letters)
	ctx := context.Background()
	if n, err := c.count(ctx, "audit"); err != nil || n != 2 {
		t.Errorf("audit: %d, %v", n, err)
	}
	if n, err := c.count(ctx, ""); err != nil || n != 3 {
		t.Errorf("all: %d, %v", n, err)
	}
}

func TestAnUnknownProcessorIsABadRequest(t *testing.T) {
	letters := newFakeLetters()
	c := control(letters)
	ctx := context.Background()
	if _, err := c.list(ctx, "orders", 10); apiCode(err) != "BAD_REQUEST" {
		t.Errorf("list: %v", err)
	}
	if _, err := c.count(ctx, "orders"); apiCode(err) != "BAD_REQUEST" {
		t.Errorf("count: %v", err)
	}
	if _, err := c.retryAll(ctx, "orders"); apiCode(err) != "BAD_REQUEST" {
		t.Errorf("retry-all: %v", err)
	}
	if len(letters.calls) != 0 {
		t.Errorf("the library was asked: %v", letters.calls)
	}
}

func TestARetryAlwaysAnswersItsResult(t *testing.T) {
	letters := newFakeLetters()
	c := control(letters)
	ctx := context.Background()
	cases := map[string]string{
		"audit:snodra.events:0:42":  `{"result":"Failed","detail":"HandlerError: again"}`,
		"audit:snodra.events:0:43":  `{"result":"Blocked","detail":"audit:snodra.events:0:42"}`,
		"audit:snodra.events:0:44":  `{"result":"Retried","detail":null}`,
		"audit:snodra.events:0:45":  `{"result":"Skipped","detail":"letter is version 2, the processor consumes version 1"}`,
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
	for _, call := range letters.calls {
		if call == "retry orders:snodra.events:0:1" || call == "retry nonsense" {
			t.Errorf("the library was asked about a letter that cannot be this service's: %s", call)
		}
	}
}

func TestRetryAllAnswersTheCounts(t *testing.T) {
	result, err := control(newFakeLetters()).retryAll(context.Background(), "audit")
	if err != nil {
		t.Fatal(err)
	}
	if got := asJSON(t, result); got != `{"retried":1,"failed":2,"blocked":3,"skipped":4}` {
		t.Errorf("retry-all %s", got)
	}
}

func TestADiscardFindsTheLetterOrNot(t *testing.T) {
	c := control(newFakeLetters())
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
