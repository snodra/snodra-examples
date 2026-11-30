package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"

	snodra "github.com/snodra/snodra-messaging-go"
)

func TestHubErrorsAnswerTheirCodeAndStatus(t *testing.T) {
	cases := []struct {
		err    error
		status int
		code   string
	}{
		{&snodra.Error{Code: snodra.CodeNoHandler}, 503, "NO_HANDLER"},
		{&snodra.Error{Code: snodra.CodeTimeout}, 504, "TIMEOUT"},
		{&snodra.Error{Code: snodra.CodeHandlerDisconnected}, 503, "HANDLER_DISCONNECTED"},
		{&snodra.Error{Code: snodra.CodeHandlerError, Message: "Rows failed at row 3"}, 502, "HANDLER_ERROR"},
		{&snodra.Error{Code: snodra.CodeUnauthenticated}, 502, "UNAUTHENTICATED"},
		{&snodra.Error{Code: snodra.CodeInvalidRequest}, 502, "INVALID_REQUEST"},
		{&snodra.Error{Code: snodra.CodePermissionDenied}, 403, "PERMISSION_DENIED"},
		{&snodra.Error{Code: snodra.CodeResourceExhausted}, 503, "RESOURCE_EXHAUSTED"},
		{&snodra.Error{Code: snodra.CodeCancelled}, 502, "CANCELLED"},
		{&snodra.Error{Code: snodra.Code(42)}, 502, "ERROR_CODE_UNSPECIFIED"},
		{fmt.Errorf("wrapped: %w", &snodra.Error{Code: snodra.CodeTimeout}), 504, "TIMEOUT"},
		{snodra.ErrNeverSent, 503, "UNAVAILABLE"},
		{fmt.Errorf("lost: %w", snodra.ErrOutcomeUnknown), 503, "UNAVAILABLE"},
		{context.DeadlineExceeded, 504, "TIMEOUT"},
		{errors.New("anything else"), 502, "ERROR_CODE_UNSPECIFIED"},
		{badRequest("x must be a number"), 400, "BAD_REQUEST"},
		{notFound("no such letter"), 404, "NOT_FOUND"},
	}
	for _, c := range cases {
		api := toAPIError(c.err)
		if api.Status != c.status || api.Code != c.code {
			t.Errorf("%v: %d %s, want %d %s", c.err, api.Status, api.Code, c.status, c.code)
		}
		if api.Message == "" {
			t.Errorf("%v: no message", c.err)
		}
	}
}

func TestAnErrorAnswerIsTheErrorBody(t *testing.T) {
	recorder := httptest.NewRecorder()
	writeError(recorder, &snodra.Error{Code: snodra.CodeHandlerError, Message: "Rows failed at row 3"})
	if recorder.Code != 502 || recorder.Header().Get("Content-Type") != "application/json" {
		t.Errorf("%d %s", recorder.Code, recorder.Header().Get("Content-Type"))
	}
	var body map[string]string
	if err := json.Unmarshal(recorder.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if body["error"] != "HANDLER_ERROR" || !strings.Contains(body["message"], "Rows failed at row 3") || len(body) != 2 {
		t.Errorf("body %v", body)
	}
}

func request(t *testing.T, target string) *http.Request {
	t.Helper()
	return httptest.NewRequest(http.MethodGet, target, nil)
}

func TestAParameterIsReadWithItsDefaultAndRefusedWhenOutOfRange(t *testing.T) {
	p, err := readParams(request(t, "/x?count=3&credit=0&take=x&item=%20&empty="))
	if err != nil {
		t.Fatal(err)
	}
	if n, err := p.integer("count", 10, 0); err != nil || n != 3 {
		t.Errorf("count %d %v", n, err)
	}
	if n, err := p.integer("maxResults", 0, 0); err != nil || n != 0 {
		t.Errorf("maxResults %d %v", n, err)
	}
	for _, name := range []string{"credit", "take", "empty"} {
		if _, err := p.integer(name, 1, 1); apiCode(err) != "BAD_REQUEST" {
			t.Errorf("%s: %v", name, err)
		}
	}
	if _, err := p.text("item", "widget"); apiCode(err) != "BAD_REQUEST" {
		t.Errorf("a blank item: %v", err)
	}
	if v, err := p.text("other", "widget"); err != nil || v != "widget" {
		t.Errorf("default %q %v", v, err)
	}
	if _, err := p.text("name", ""); apiCode(err) != "BAD_REQUEST" {
		t.Errorf("a required name: %v", err)
	}
	if p.get("empty") != "" || p.get("missing") != "" || p.get("count") != "3" {
		t.Error("get")
	}
	if _, err := readParams(request(t, "/x?a=%zz")); apiCode(err) != "BAD_REQUEST" {
		t.Errorf("a query string that cannot be read: %v", err)
	}
}

func TestAValueIsAJSONStringThatIsNotBlank(t *testing.T) {
	if v, err := bodyValue([]byte(`{"value":"Ada"}`)); err != nil || v != "Ada" {
		t.Errorf("%q %v", v, err)
	}
	for _, body := range []string{`{"value":" "}`, `{"value":3}`, `{}`, `not json`, `[]`, ``} {
		if _, err := bodyValue([]byte(body)); apiCode(err) != "BAD_REQUEST" {
			t.Errorf("%q: %v", body, err)
		}
	}
}

func TestInfoSaysWhatTheServiceIs(t *testing.T) {
	app, _ := testApp(t)
	s := &server{settings: Settings{Service: "example-c", Instance: "c1", Neighbour: "example-d"}, app: app}
	recorder := httptest.NewRecorder()
	newRouter(s).ServeHTTP(recorder, request(t, "/info"))
	if recorder.Code != 200 {
		t.Fatalf("%d %s", recorder.Code, recorder.Body)
	}
	var info map[string]any
	if err := json.Unmarshal(recorder.Body.Bytes(), &info); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{"service": "example-c", "language": "go", "library": "github.com/snodra/snodra-messaging-go",
		"instance": "c1", "neighbour": "example-d", "rejection": nil}
	for k, v := range want {
		if info[k] != v {
			t.Errorf("%s = %v, want %v", k, info[k], v)
		}
	}
	if !regexp.MustCompile(`^\d+\.\d+\.\d+$`).MatchString(fmt.Sprint(info["libraryVersion"])) {
		t.Errorf("libraryVersion %v", info["libraryVersion"])
	}
}

func TestAnUnknownPathIsANotFoundError(t *testing.T) {
	app, _ := testApp(t)
	recorder := httptest.NewRecorder()
	newRouter(&server{app: app}).ServeHTTP(recorder, request(t, "/nothing/here"))
	if recorder.Code != 404 || !strings.Contains(recorder.Body.String(), `"error":"NOT_FOUND"`) {
		t.Errorf("%d %s", recorder.Code, recorder.Body)
	}
}
