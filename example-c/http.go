package main

// The HTTP side (contracts/http.md): what every route shares, the router, GET /info, the parameters and the error
// answers.
//
// Every error answer is {"error", "message"}: BAD_REQUEST (400) and NOT_FOUND (404) are the service's own; a request
// through the hub that fails answers the hub's error code name with its status, UNAVAILABLE (503) when no hub took it
// (toAPIError).

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"math"
	"net/http"
	"net/url"
	"strconv"
	"strings"

	snodra "github.com/snodra/snodra-messaging-go"
)

// server is what the routes share.
type server struct {
	settings Settings
	app      *snodra.App
	dice     *Dice
	shared   *Shared
	seen     *EventsSeen
	audit    *Audit
	letters  *deadLetterControl
	schedule *Schedule
	payments *Payments
	partner  *Partner
}

// newRouter is every route of the service; anything else is a 404 NOT_FOUND.
func newRouter(s *server) http.Handler {
	mux := http.NewServeMux()
	mux.Handle("GET /info", endpoint(s.info))
	s.scheduleRoutes(mux)
	s.ringRoutes(mux)
	s.eventRoutes(mux)
	s.sharedRoutes(mux)
	s.partnerRoutes(mux)
	s.auditRoutes(mux)
	s.deadLetterRoutes(mux)
	s.storyRoutes(mux)
	mux.Handle("/", endpoint(func(*http.Request) (int, any, error) {
		return 0, nil, notFound("no such resource")
	}))
	return mux
}

// Info is GET /info's answer.
type Info struct {
	Service        string  `json:"service"`
	Language       string  `json:"language"`
	Library        string  `json:"library"`
	LibraryVersion string  `json:"libraryVersion"`
	Instance       string  `json:"instance"`
	Neighbour      string  `json:"neighbour"`
	Rejection      *string `json:"rejection"`
	ThroughHub     bool    `json:"throughHub"`
}

// libraryModule is the library's module path, its published name.
const libraryModule = "github.com/snodra/snodra-messaging-go"

// info is GET /info: rejection is the message of the newest refusal of this instance's Register by any hub since it
// started (the library keeps it after a hub accepts again), or null; throughHub whether the library sends every command
// and query through a hub (SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB).
func (s *server) info(*http.Request) (int, any, error) {
	var rejection *string
	if r, ok := s.app.Rejection(); ok {
		text := r.Message
		if text == "" {
			text = r.Code
		}
		rejection = &text
	}
	return http.StatusOK, Info{
		Service:  s.settings.Service,
		Language: "go",
		Library:  libraryModule,
		// The version the build resolved, written without Go's leading v.
		LibraryVersion: strings.TrimPrefix(snodra.Version, "v"),
		Instance:       s.settings.Instance,
		Neighbour:      s.settings.Neighbour,
		Rejection:      rejection,
		ThroughHub:     s.settings.ThroughHub,
	}, nil
}

// answer is a route's 200 with body, or its error.
func answer[T any](body T, err error) (int, any, error) {
	if err != nil {
		return 0, nil, err
	}
	return http.StatusOK, body, nil
}

// endpoint is a route: its status and its JSON body (none when nil), or an error answered as an error body.
type endpoint func(r *http.Request) (status int, body any, err error)

func (e endpoint) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	status, body, err := e(r)
	if err != nil {
		writeError(w, err)
		return
	}
	if body == nil {
		w.WriteHeader(status)
		return
	}
	writeJSON(w, status, body)
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	data, err := json.Marshal(body)
	if err != nil {
		writeError(w, fmt.Errorf("the answer cannot be written: %w", err))
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_, _ = w.Write(data)
}

// writeError answers err as {"error", "message"} with its status.
func writeError(w http.ResponseWriter, err error) {
	api := toAPIError(err)
	if api.Status >= 500 {
		slog.Warn("request failed", "error", api.Code, "message", api.Message)
	}
	writeJSON(w, api.Status, map[string]string{"error": api.Code, "message": api.Message})
}

// apiError is an error answer: its status, its error code and its message (for people).
type apiError struct {
	Status  int
	Code    string
	Message string
}

func (e *apiError) Error() string { return e.Code + ": " + e.Message }

func badRequest(format string, args ...any) *apiError {
	return &apiError{Status: http.StatusBadRequest, Code: "BAD_REQUEST", Message: fmt.Sprintf(format, args...)}
}

func notFound(format string, args ...any) *apiError {
	return &apiError{Status: http.StatusNotFound, Code: "NOT_FOUND", Message: fmt.Sprintf(format, args...)}
}

// codeStatus is the status of each hub error code (contracts/http.md, "Errors").
var codeStatus = map[snodra.Code]int{
	snodra.CodeNoHandler:           http.StatusServiceUnavailable,
	snodra.CodeTimeout:             http.StatusGatewayTimeout,
	snodra.CodeHandlerDisconnected: http.StatusServiceUnavailable,
	snodra.CodeHandlerError:        http.StatusBadGateway,
	snodra.CodeUnauthenticated:     http.StatusBadGateway,
	snodra.CodeInvalidRequest:      http.StatusBadGateway,
	snodra.CodePermissionDenied:    http.StatusForbidden,
	snodra.CodeResourceExhausted:   http.StatusServiceUnavailable,
	snodra.CodeCancelled:           http.StatusBadGateway,
}

// toAPIError is how err is answered. The service's own errors keep theirs. A failed request through the hub answers
// the code of the hub's or the handler's *snodra.Error; ErrNeverSent (written to no hub) and ErrOutcomeUnknown (its
// hub stream was lost) are the service's own UNAVAILABLE; a deadline that passed is TIMEOUT; anything else has no
// code.
func toAPIError(err error) *apiError {
	var api *apiError
	if errors.As(err, &api) {
		return api
	}
	message := err.Error()
	var hub *snodra.Error
	switch {
	case errors.As(err, &hub):
		if status, ok := codeStatus[hub.Code]; ok {
			return &apiError{Status: status, Code: hub.Code.String(), Message: message}
		}
		return &apiError{Status: http.StatusBadGateway, Code: "ERROR_CODE_UNSPECIFIED", Message: message}
	case errors.Is(err, snodra.ErrNeverSent), errors.Is(err, snodra.ErrOutcomeUnknown):
		return &apiError{Status: http.StatusServiceUnavailable, Code: "UNAVAILABLE", Message: message}
	case errors.Is(err, context.DeadlineExceeded):
		return &apiError{Status: http.StatusGatewayTimeout, Code: "TIMEOUT", Message: message}
	default:
		return &apiError{Status: http.StatusBadGateway, Code: "ERROR_CODE_UNSPECIFIED", Message: message}
	}
}

// params are a request's query parameters.
type params url.Values

// readParams reads the query string; one that cannot be read is a 400.
func readParams(r *http.Request) (params, error) {
	values, err := url.ParseQuery(r.URL.RawQuery)
	if err != nil {
		return nil, badRequest("the query string cannot be read: %v", err)
	}
	return params(values), nil
}

// get is the value of name, "" when it is absent or empty.
func (p params) get(name string) string {
	return url.Values(p).Get(name)
}

// text is name as a string that is not blank; fallback when it is absent ("": it is required).
func (p params) text(name, fallback string) (string, error) {
	values, present := p[name]
	if !present {
		if fallback == "" {
			return "", badRequest("%s is required", name)
		}
		return fallback, nil
	}
	if strings.TrimSpace(values[0]) == "" {
		return "", badRequest("%s must not be blank", name)
	}
	return values[0], nil
}

// integer is name as an integer of at least minimum; fallback when it is absent.
func (p params) integer(name string, fallback, minimum int64) (int64, error) {
	values, present := p[name]
	if !present {
		return fallback, nil
	}
	n, err := strconv.ParseInt(strings.TrimSpace(values[0]), 10, 64)
	if err != nil {
		return 0, badRequest("%s must be a number", name)
	}
	if n < minimum {
		return 0, badRequest("%s must be at least %d", name, minimum)
	}
	return n, nil
}

// maxBody is the most of a request body the service reads.
const maxBody = 1 << 20

// readBody is r's body, at most maxBody bytes.
func readBody(r *http.Request) ([]byte, error) {
	body, err := io.ReadAll(io.LimitReader(r.Body, maxBody))
	if err != nil {
		return nil, badRequest("the body cannot be read: %v", err)
	}
	return body, nil
}

// bodyValue is the value of a request body {"value": "..."}: a JSON string that is not blank.
func bodyValue(body []byte) (string, error) {
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(body, &fields); err != nil {
		return "", badRequest("the body is not a JSON object: %v", err)
	}
	var value string
	raw, ok := fields["value"]
	if !ok || json.Unmarshal(raw, &value) != nil {
		return "", badRequest("value must be a JSON string")
	}
	if strings.TrimSpace(value) == "" {
		return "", badRequest("value must not be blank")
	}
	return value, nil
}

// bodyFields are the fields of a JSON object body, each as written.
type bodyFields map[string]json.RawMessage

// readFields reads a body that must be a JSON object.
func readFields(body []byte) (bodyFields, error) {
	var fields bodyFields
	if err := json.Unmarshal(body, &fields); err != nil || fields == nil {
		return nil, badRequest("the body is not a JSON object")
	}
	return fields, nil
}

// has says whether the body names the field, whatever its value.
func (f bodyFields) has(name string) bool {
	_, ok := f[name]
	return ok
}

// isNull says whether raw is the JSON null, which decodes into a Go value without an error.
func isNull(raw json.RawMessage) bool {
	return bytes.Equal(bytes.TrimSpace(raw), []byte("null"))
}

// text is the field name as a JSON string that is not blank; missing, null, another JSON type or blank is a 400.
func (f bodyFields) text(name string) (string, error) {
	raw, ok := f[name]
	if !ok {
		return "", badRequest("%s is required", name)
	}
	var value string
	if isNull(raw) || json.Unmarshal(raw, &value) != nil {
		return "", badRequest("%s must be a JSON string", name)
	}
	if strings.TrimSpace(value) == "" {
		return "", badRequest("%s must not be blank", name)
	}
	return value, nil
}

// integer is the field name as a JSON integer of at least minimum: any JSON number with an integral value (3, 3.0,
// 3e0, as JSON Schema's integer) within a 32-bit signed integer. Missing, null, a string, a boolean or another JSON
// type, a number with a fractional part and one beyond int32 (above 2147483647) are a 400.
func (f bodyFields) integer(name string, minimum int64) (int64, error) {
	raw, ok := f[name]
	if !ok {
		return 0, badRequest("%s is required", name)
	}
	value, err := integral(raw)
	if err != nil {
		return 0, badRequest("%s %s", name, err)
	}
	if value > math.MaxInt32 || value < math.MinInt32 {
		return 0, badRequest("%s is too large", name)
	}
	if value < minimum {
		return 0, badRequest("%s must be at least %d", name, minimum)
	}
	return value, nil
}

// beyondInt64 is 2^63, the first integral float64 beyond int64.
const beyondInt64 = 1 << 63

// integral is raw, a JSON number, as an int64 when its value is integral: 3, 3.0 and 3e0 are 3. A JSON string holding
// a number is no number here (json.Number would take it).
func integral(raw json.RawMessage) (int64, error) {
	literal := string(bytes.TrimSpace(raw))
	var number json.Number
	if literal == "" || literal[0] == '"' || json.Unmarshal([]byte(literal), &number) != nil {
		return 0, errors.New("must be a JSON integer")
	}
	if n, err := strconv.ParseInt(literal, 10, 64); err == nil {
		return n, nil
	}
	f, err := strconv.ParseFloat(literal, 64)
	switch {
	case err != nil && !errors.Is(err, strconv.ErrRange):
		return 0, errors.New("must be a JSON integer")
	case math.IsInf(f, 0) || (f == math.Trunc(f) && (f >= beyondInt64 || f < -beyondInt64)):
		return 0, errors.New("is too large")
	case f != math.Trunc(f):
		return 0, errors.New("must be a JSON integer")
	}
	return int64(f), nil
}
