package main

// The administration of the dead letters (contracts/http.md, "Audit": /audit/dead-letters/**), through the library.
//
// The library keeps the letters in the message store and administers them in the instance that runs their processor
// (App.DeadLetters): the same code the hub's processor controls run. These endpoints call it directly, so they need
// no hub, no hub write token and no HTTP round trip; a foreign processor is refused before the library is asked.
//
// The answers are the contract's: a retry is always a 200 with its result (an unknown letter is NotFound), a discard
// of an unknown letter is a 404 NOT_FOUND, and an unknown processor is a 400.

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"strings"

	snodra "github.com/snodra/snodra-messaging-go"
)

// processors are this service's event processors: the toy events' default and the audit notes' audit.
var processors = []string{"default", auditProcessor}

// deadLetterAdmin is the part of the library's DeadLetters this service uses.
type deadLetterAdmin interface {
	List(ctx context.Context, processor string, limit int) ([]snodra.DeadLetter, error)
	Count(ctx context.Context, processor string) (int64, error)
	Retry(ctx context.Context, id string) (snodra.RetryResult, error)
	RetryAll(ctx context.Context, processor string) (snodra.RetryAllResult, error)
	Discard(ctx context.Context, id string) (bool, error)
}

// deadLetterControl administers the dead letters of the library's instance.
type deadLetterControl struct {
	letters deadLetterAdmin
}

// newDeadLetterControl is the library's dead-letter administration of app.
func newDeadLetterControl(app *snodra.App) *deadLetterControl {
	return &deadLetterControl{letters: app.DeadLetters()}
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

// optional is text as a pointer, nil when it is empty.
func optional(text string) *string {
	if text == "" {
		return nil
	}
	return &text
}

// view is letter as the contract shows it.
func view(letter snodra.DeadLetter) LetterView {
	return LetterView{
		ID:        letter.ID,
		Processor: letter.Processor,
		Key:       letter.Key,
		EventType: optional(letter.EventType),
		Reason:    letter.Reason.String(),
		Attempts:  int64(letter.Attempts),
		Error:     letter.Error.Type + ": " + letter.Error.Message,
		BlockedBy: optional(letter.BlockedBy),
	}
}

// known is processor when it is one of this service's; an empty one is every processor.
func known(processor string) error {
	if processor == "" || slices.Contains(processors, processor) {
		return nil
	}
	return badRequest("%s is not a processor of this service (%s)", processor, strings.Join(processors, ", "))
}

// processorOf is the processor of the letter id (`<processor>:<source>:<segment>:<position>`), when it is one of this
// service's.
func processorOf(id string) (string, bool) {
	processor, _, found := strings.Cut(id, ":")
	return processor, found && slices.Contains(processors, processor)
}

// libraryFailure turns a library refusal into this service's answer: an invalid processor is a 400, an instance that
// keeps no letters is UNAVAILABLE, and anything else is returned as it is.
func libraryFailure(err error) error {
	if err == nil {
		return nil
	}
	switch {
	case errors.Is(err, snodra.ErrInvalid):
		return badRequest("%v", err)
	case errors.Is(err, snodra.ErrDeadLettersNotKept):
		return &apiError{Status: 503, Code: "UNAVAILABLE", Message: err.Error()}
	default:
		return err
	}
}

// list is the letters of processor (every processor's when it is empty), oldest first, at most limit.
func (c *deadLetterControl) list(ctx context.Context, processor string, limit int64) ([]LetterView, error) {
	if err := known(processor); err != nil {
		return nil, err
	}
	letters, err := c.letters.List(ctx, processor, int(limit))
	if err != nil {
		return nil, libraryFailure(err)
	}
	views := make([]LetterView, 0, len(letters))
	for _, letter := range letters {
		views = append(views, view(letter))
	}
	return views, nil
}

// count is how many letters processor has (every processor of the service when it is empty).
func (c *deadLetterControl) count(ctx context.Context, processor string) (int64, error) {
	if err := known(processor); err != nil {
		return 0, err
	}
	count, err := c.letters.Count(ctx, processor)
	if err != nil {
		return 0, libraryFailure(err)
	}
	return count, nil
}

// notFoundRetry is the result of a retry of a letter that does not exist.
var notFoundRetry = RetryView{Result: "NotFound"}

// retryDetail is the contract's detail for a retry outcome.
func retryDetail(result snodra.RetryResult) *string {
	switch result.Outcome {
	case snodra.RetryFailed:
		return optional(result.Message)
	case snodra.RetryBlocked:
		return optional(result.HeadID)
	case snodra.RetrySkipped:
		return optional(fmt.Sprintf("letter is version %d, the processor consumes version %d",
			result.LetterVersion, result.ConsumedVersion))
	default:
		return nil
	}
}

// retry retries the letter id once. Whatever the retry did is its result, always a 200.
func (c *deadLetterControl) retry(ctx context.Context, id string) (RetryView, error) {
	if _, ok := processorOf(id); !ok {
		return notFoundRetry, nil
	}
	result, err := c.letters.Retry(ctx, id)
	if err != nil {
		return RetryView{}, libraryFailure(err)
	}
	return RetryView{Result: result.Outcome.String(), Detail: retryDetail(result)}, nil
}

// retryAll retries every letter of processor, key by key in order.
func (c *deadLetterControl) retryAll(ctx context.Context, processor string) (RetryAllView, error) {
	if err := known(processor); err != nil {
		return RetryAllView{}, err
	}
	result, err := c.letters.RetryAll(ctx, processor)
	if err != nil {
		return RetryAllView{}, libraryFailure(err)
	}
	return RetryAllView{Retried: int64(result.Retried), Failed: int64(result.Failed),
		Blocked: int64(result.Blocked), Skipped: int64(result.Skipped)}, nil
}

// discard discards the letter id: false when there is no such letter.
func (c *deadLetterControl) discard(ctx context.Context, id string) (bool, error) {
	if _, ok := processorOf(id); !ok {
		return false, nil
	}
	found, err := c.letters.Discard(ctx, id)
	if err != nil {
		return false, libraryFailure(err)
	}
	return found, nil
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
