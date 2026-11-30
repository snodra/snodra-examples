package main

// The administration of the dead letters (contracts/http.md, "Audit": /audit/dead-letters/**), through the hub.
//
// The Go library parks the letters in the message store and works them only through the hub: it answers the hub's
// dead-letter control actions (list, retry, retry-all, discard) and has no local administration API. So these
// endpoints call the hub's processor-control HTTP API (/api/v1/services/<service>/processors/<processor>/...), which
// asks the instance with the freshest status, with the hubs' write token as the credential (read from its file at
// every call, so a new token needs no restart). The hubs are tried in the order given until one answers.
//
// The answers are the contract's, whatever the hub's shape: a retry is always a 200 with its result (an unknown letter
// is NotFound), a discard of an unknown letter is a 404 NOT_FOUND, and an unknown processor is a 400.

import (
	"bytes"
	"cmp"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"slices"
	"strings"
	"time"
)

// processors are this service's event processors: the toy events' default and the audit notes' audit.
var processors = []string{"default", auditProcessor}

const (
	// hubLetterLimit is the most letters the hub lists at once.
	hubLetterLimit = 100
	// hubCallTimeout bounds one call to one hub.
	hubCallTimeout = 30 * time.Second
)

// hubControl calls the hubs' dead-letter API for one service.
type hubControl struct {
	urls      []string
	tokenFile string
	service   string
	client    *http.Client
}

func newHubControl(urls []string, tokenFile, service string) *hubControl {
	return &hubControl{urls: urls, tokenFile: tokenFile, service: service,
		client: &http.Client{Timeout: hubCallTimeout}}
}

// LetterView is one dead letter as GET /audit/dead-letters shows it.
type LetterView struct {
	ID        string  `json:"id"`
	Processor string  `json:"processor"`
	Key       *string `json:"key"`
	EventType *string `json:"eventType"`
	Reason    string  `json:"reason"`
	Attempts  int64   `json:"attempts"`
	Error     string  `json:"error"`
	BlockedBy *string `json:"blockedBy"`
	parkedAt  int64
}

// RetryView is what a retry did: its result and the detail (the failure, the blocking letter, the versions).
type RetryView struct {
	Result string  `json:"result"`
	Detail *string `json:"detail"`
}

// RetryAllView is POST /audit/dead-letters/retry-all's answer.
type RetryAllView struct {
	Retried int64 `json:"retried"`
	Failed  int64 `json:"failed"`
	Blocked int64 `json:"blocked"`
	Skipped int64 `json:"skipped"`
}

// hubLetter is a letter as the hub lists it; an empty key, type or blockedBy means none.
type hubLetter struct {
	ID           string `json:"id"`
	Processor    string `json:"processor"`
	Key          string `json:"key"`
	EventType    string `json:"eventType"`
	Reason       string `json:"reason"`
	ErrorType    string `json:"errorType"`
	ErrorMessage string `json:"errorMessage"`
	BlockedBy    string `json:"blockedBy"`
	Attempts     int64  `json:"attempts"`
	ParkedAtMs   int64  `json:"parkedAtMs"`
}

// hubAnswer is the fields of the hub's dead-letter answers this service reads.
type hubAnswer struct {
	Total   int64       `json:"total"`
	Letters []hubLetter `json:"letters"`
	Result  *string     `json:"result"`
	Detail  string      `json:"detail"`
	Error   string      `json:"error"`
	RetryAllView
}

func optional(text string) *string {
	if text == "" {
		return nil
	}
	return &text
}

func (l hubLetter) view() LetterView {
	return LetterView{
		ID: l.ID, Processor: l.Processor, Key: optional(l.Key), EventType: optional(l.EventType),
		Reason: l.Reason, Attempts: l.Attempts, Error: l.ErrorType + ": " + l.ErrorMessage,
		BlockedBy: optional(l.BlockedBy), parkedAt: l.ParkedAtMs,
	}
}

// known is processor when it is one of this service's; an empty one is every processor.
func known(processor string) ([]string, error) {
	if processor == "" {
		return processors, nil
	}
	if !slices.Contains(processors, processor) {
		return nil, badRequest("%s is not a processor of this service (%s)", processor, strings.Join(processors, ", "))
	}
	return []string{processor}, nil
}

// processorOf is the processor of the letter id (`<processor>:<source>:<segment>:<position>`), when it is one of this
// service's.
func processorOf(id string) (string, bool) {
	processor, _, found := strings.Cut(id, ":")
	return processor, found && slices.Contains(processors, processor)
}

// call sends method path to the first hub that answers; the status and the body of its answer. No hub answering is
// UNAVAILABLE.
func (h *hubControl) call(ctx context.Context, method, path string) (int, []byte, error) {
	token := ""
	if h.tokenFile != "" {
		data, err := os.ReadFile(h.tokenFile)
		if err != nil {
			return 0, nil, &apiError{Status: http.StatusServiceUnavailable, Code: "UNAVAILABLE",
				Message: fmt.Sprintf("the hubs' write token cannot be read: %v", err)}
		}
		token = strings.TrimSpace(string(data))
	}
	var failures []string
	for _, base := range h.urls {
		request, err := http.NewRequestWithContext(ctx, method, base+path, nil)
		if err != nil {
			return 0, nil, err
		}
		if token != "" {
			request.Header.Set("Authorization", "Bearer "+token)
		}
		response, err := h.client.Do(request)
		if err != nil {
			failures = append(failures, err.Error())
			continue
		}
		body, err := io.ReadAll(io.LimitReader(response.Body, maxBody))
		_ = response.Body.Close()
		if err != nil {
			failures = append(failures, err.Error())
			continue
		}
		return response.StatusCode, body, nil
	}
	return 0, nil, &apiError{Status: http.StatusServiceUnavailable, Code: "UNAVAILABLE",
		Message: "no hub answered: " + strings.Join(failures, "; ")}
}

// path is the hub's route of processor, then the given segments, escaped.
func (h *hubControl) path(processor string, segments ...string) string {
	parts := []string{"/api/v1/services", url.PathEscape(h.service), "processors", url.PathEscape(processor)}
	for _, s := range segments {
		parts = append(parts, url.PathEscape(s))
	}
	return strings.Join(parts, "/")
}

// hubFailure is an answer of the hub this service has no use for, as an error answer.
func hubFailure(status int, body []byte) *apiError {
	var answer hubAnswer
	message := strings.TrimSpace(string(body))
	if json.Unmarshal(body, &answer) == nil && answer.Error != "" {
		message = answer.Error
	}
	message = fmt.Sprintf("the hub answered %d: %s", status, message)
	switch status {
	case http.StatusUnauthorized, http.StatusForbidden:
		return &apiError{Status: http.StatusForbidden, Code: "PERMISSION_DENIED", Message: message}
	case http.StatusNotFound:
		// No live instance of this service reports the processor (yet).
		return &apiError{Status: http.StatusServiceUnavailable, Code: "NO_HANDLER", Message: message}
	case http.StatusGatewayTimeout:
		return &apiError{Status: http.StatusGatewayTimeout, Code: "TIMEOUT", Message: message}
	default:
		return &apiError{Status: http.StatusBadGateway, Code: "ERROR_CODE_UNSPECIFIED", Message: message}
	}
}

// page is the hub's first page of processor's letters, at most limit (1 to hubLetterLimit), and its total.
func (h *hubControl) page(ctx context.Context, processor string, limit int64) (hubAnswer, error) {
	path := h.path(processor, "dead-letters") + fmt.Sprintf("?limit=%d", limit)
	status, body, err := h.call(ctx, http.MethodGet, path)
	if err != nil {
		return hubAnswer{}, err
	}
	var answer hubAnswer
	if status != http.StatusOK || json.Unmarshal(body, &answer) != nil {
		return hubAnswer{}, hubFailure(status, body)
	}
	return answer, nil
}

// list is the letters of processor (every processor's when it is empty), oldest first, at most limit; the hub hands
// out at most hubLetterLimit of a processor at a time.
func (h *hubControl) list(ctx context.Context, processor string, limit int64) ([]LetterView, error) {
	wanted, err := known(processor)
	if err != nil {
		return nil, err
	}
	letters := []LetterView{}
	for _, p := range wanted {
		answer, err := h.page(ctx, p, min(limit, hubLetterLimit))
		if err != nil {
			return nil, err
		}
		for _, l := range answer.Letters {
			letters = append(letters, l.view())
		}
	}
	slices.SortStableFunc(letters, func(a, b LetterView) int {
		return cmp.Or(cmp.Compare(a.parkedAt, b.parkedAt), cmp.Compare(a.ID, b.ID))
	})
	if int64(len(letters)) > limit {
		letters = letters[:limit]
	}
	return letters, nil
}

// count is how many letters processor has (every processor of the service when it is empty).
func (h *hubControl) count(ctx context.Context, processor string) (int64, error) {
	wanted, err := known(processor)
	if err != nil {
		return 0, err
	}
	var total int64
	for _, p := range wanted {
		answer, err := h.page(ctx, p, 1)
		if err != nil {
			return 0, err
		}
		total += answer.Total
	}
	return total, nil
}

// notFoundRetry is the result of a retry of a letter that does not exist.
var notFoundRetry = RetryView{Result: "NotFound"}

// retry retries the letter id once. Whatever the retry did is its result; the hub answers some of them with 404 or
// 409, the contract always with 200.
func (h *hubControl) retry(ctx context.Context, id string) (RetryView, error) {
	processor, ok := processorOf(id)
	if !ok {
		return notFoundRetry, nil
	}
	status, body, err := h.call(ctx, http.MethodPost, h.path(processor, "dead-letters", id, "retry"))
	if err != nil {
		return RetryView{}, err
	}
	var answer hubAnswer
	if json.Unmarshal(body, &answer) == nil && answer.Result != nil {
		return RetryView{Result: *answer.Result, Detail: optional(answer.Detail)}, nil
	}
	if status == http.StatusNotFound {
		return notFoundRetry, nil // no live instance reports the processor: it holds no such letter
	}
	return RetryView{}, hubFailure(status, body)
}

// retryAll retries every letter of processor, key by key in order.
func (h *hubControl) retryAll(ctx context.Context, processor string) (RetryAllView, error) {
	if !slices.Contains(processors, processor) {
		return RetryAllView{}, badRequest("%s is not a processor of this service (%s)", processor,
			strings.Join(processors, ", "))
	}
	status, body, err := h.call(ctx, http.MethodPost, h.path(processor, "dead-letters", "retry-all"))
	if err != nil {
		return RetryAllView{}, err
	}
	var answer hubAnswer
	if status != http.StatusOK || json.Unmarshal(body, &answer) != nil {
		return RetryAllView{}, hubFailure(status, body)
	}
	return answer.RetryAllView, nil
}

// discard discards the letter id: false when there is no such letter.
func (h *hubControl) discard(ctx context.Context, id string) (bool, error) {
	processor, ok := processorOf(id)
	if !ok {
		return false, nil
	}
	status, body, err := h.call(ctx, http.MethodDelete, h.path(processor, "dead-letters", id))
	if err != nil {
		return false, err
	}
	switch status {
	case http.StatusOK:
		return true, nil
	case http.StatusNotFound:
		return false, nil
	default:
		return false, hubFailure(status, bytes.TrimSpace(body))
	}
}

func (s *server) deadLetterRoutes(mux *http.ServeMux) {
	mux.Handle("GET /audit/dead-letters", endpoint(s.listLetters))
	mux.Handle("GET /audit/dead-letters/count", endpoint(s.countLetters))
	mux.Handle("POST /audit/dead-letters/retry-all", endpoint(s.retryAllLetters))
	mux.Handle("POST /audit/dead-letters/{id}/retry", endpoint(s.retryLetter))
	mux.Handle("DELETE /audit/dead-letters/{id}", endpoint(s.discardLetter))
}

func (s *server) listLetters(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	limit, err := p.integer("limit", 100, 1)
	if err != nil {
		return 0, nil, err
	}
	letters, err := s.letters.list(r.Context(), p.get("processor"), limit)
	if err != nil {
		return 0, nil, err
	}
	return http.StatusOK, letters, nil
}

func (s *server) countLetters(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	count, err := s.letters.count(r.Context(), p.get("processor"))
	if err != nil {
		return 0, nil, err
	}
	return http.StatusOK, map[string]int64{"count": count}, nil
}

// retryLetter is always a 200 with the result, an unknown letter included (NotFound).
func (s *server) retryLetter(r *http.Request) (int, any, error) {
	result, err := s.letters.retry(r.Context(), r.PathValue("id"))
	if err != nil {
		return 0, nil, err
	}
	return http.StatusOK, result, nil
}

func (s *server) retryAllLetters(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	processor := p.get("processor")
	if processor == "" {
		processor = auditProcessor
	}
	result, err := s.letters.retryAll(r.Context(), processor)
	if err != nil {
		return 0, nil, err
	}
	return http.StatusOK, result, nil
}

// discardLetter is a 200 with no body; 404 NOT_FOUND when there is no such letter.
func (s *server) discardLetter(r *http.Request) (int, any, error) {
	id := r.PathValue("id")
	found, err := s.letters.discard(r.Context(), id)
	if err != nil {
		return 0, nil, err
	}
	if !found {
		return 0, nil, notFound("no dead letter %s", id)
	}
	return http.StatusOK, nil, nil
}
