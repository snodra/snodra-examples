package main

// The audit processor (contracts/http.md, "Audit").
//
// audit is a named event processor: its own Kafka consumer group (example-c.audit), its own markers and dead letters.
// It consumes every service's examples.AuditNote. Its handler fails on a note whose text starts with "fail-" (always)
// or with "poison" while the failure switch is on: after the library's attempts the note becomes a dead letter, and
// the later notes of its key are parked behind it (SEQUENCED) while other keys flow. A second handler, registered with
// DisallowReplay, stands for a side effect that must happen once (it would notify someone): a reset replays the first
// handler, never it. The reset handler records each reset before the replay.
//
// The HTTP side publishes notes, flips the switch and lists what was handled, notified and reset; the dead letters
// are in deadletters.go. The sandbox is closed; a real service puts its own authorization in front of such
// endpoints.

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"

	snodra "github.com/snodra/snodra-messaging-go"
)

const (
	// auditProcessor is the processor's name.
	auditProcessor = "audit"
	// failPrefix: a note whose text starts with it always fails.
	failPrefix = "fail-"
	// poisonPrefix: while the switch is on, a note whose text starts with it fails.
	poisonPrefix = "poison"
)

// Audit is what the audit processor handled, notified and reset, and its failure switch.
type Audit struct {
	failing  atomic.Bool
	mu       sync.Mutex
	handled  []AuditNote
	notified []AuditNote
	resets   []ResetView
}

func newAudit() *Audit {
	return &Audit{}
}

// ResetView is one reset as GET /audit/resets shows it.
type ResetView struct {
	OperationID string `json:"operationId"`
	// Target is earliest, latest, timestamp <ms> or offsets {<partition>=<offset>, ...}.
	Target string      `json:"target"`
	Ranges []RangeView `json:"ranges"`
}

// RangeView is a replayed range on Kafka: offsets from <= offset < until of partition.
type RangeView struct {
	Partition int64 `json:"partition"`
	From      int64 `json:"from"`
	Until     int64 `json:"until"`
}

// registerAudit registers the audit processor's handler, its replay-free notifier and its reset handler.
func registerAudit(app *snodra.App, audit *Audit) error {
	if err := snodra.EventHandler(app, audit.handle, snodra.ProcessingGroup(auditProcessor)); err != nil {
		return err
	}
	err := snodra.EventHandler(app, audit.notify, snodra.ProcessingGroup(auditProcessor), snodra.DisallowReplay())
	if err != nil {
		return err
	}
	return snodra.ResetHandler(app, auditProcessor, audit.reset)
}

// handle is the processor's handler: fails a fail- note, and a poison note while the switch is on; records the others.
func (a *Audit) handle(_ context.Context, note AuditNote) error {
	switch {
	case strings.HasPrefix(note.Text, failPrefix):
		return fmt.Errorf("the note %s fails on purpose", note.Text)
	case a.failing.Load() && strings.HasPrefix(note.Text, poisonPrefix):
		return fmt.Errorf("the audit processor is failing on demand (key=%s text=%s)", note.Key, note.Text)
	}
	slog.Info("audited", "key", note.Key, "text", note.Text)
	a.mu.Lock()
	defer a.mu.Unlock()
	a.handled = append(a.handled, note)
	return nil
}

func (a *Audit) setFailing(on bool) { a.failing.Store(on) }
func (a *Audit) isFailing() bool    { return a.failing.Load() }

func (a *Audit) handledNotes() []AuditNote {
	a.mu.Lock()
	defer a.mu.Unlock()
	return append([]AuditNote{}, a.handled...)
}

// notify is the second handler: each note once, also when the processor attempts the note again after the first
// handler failed on it (both run in one transaction, so a failure of either repeats both).
func (a *Audit) notify(_ context.Context, note AuditNote) error {
	a.mu.Lock()
	defer a.mu.Unlock()
	for _, n := range a.notified {
		if n == note {
			return nil
		}
	}
	a.notified = append(a.notified, note)
	return nil
}

func (a *Audit) notifiedNotes() []AuditNote {
	a.mu.Lock()
	defer a.mu.Unlock()
	return append([]AuditNote{}, a.notified...)
}

// reset is the reset handler: records the reset (the processor keeps no projection to clear).
func (a *Audit) reset(_ context.Context, reset snodra.ResetContext) error {
	view := resetView(reset)
	slog.Info("audit reset", "operation", view.OperationID, "target", view.Target, "ranges", len(view.Ranges))
	a.mu.Lock()
	defer a.mu.Unlock()
	a.resets = append(a.resets, view)
	return nil
}

func (a *Audit) resetViews() []ResetView {
	a.mu.Lock()
	defer a.mu.Unlock()
	return append([]ResetView{}, a.resets...)
}

// resetView is reset as GET /audit/resets shows it. On Kafka a segment is a partition and a position an offset, both
// decimal.
func resetView(reset snodra.ResetContext) ResetView {
	number := func(text string) int64 {
		n, err := strconv.ParseInt(text, 10, 64)
		if err != nil {
			return -1
		}
		return n
	}
	var target string
	switch t := reset.Target.(type) {
	case snodra.ResetEarliest:
		target = "earliest"
	case snodra.ResetLatest:
		target = "latest"
	case snodra.ResetTimestamp:
		target = fmt.Sprintf("timestamp %d", t.TimestampMs)
	case snodra.ResetPositions:
		positions := make([]string, 0, len(t.Positions))
		for _, p := range t.Positions {
			positions = append(positions, p.Segment+"="+p.Position)
		}
		target = "offsets {" + strings.Join(positions, ", ") + "}"
	default:
		target = fmt.Sprintf("%v", t)
	}
	ranges := make([]RangeView, 0, len(reset.Ranges))
	for _, r := range reset.Ranges {
		ranges = append(ranges, RangeView{Partition: number(r.Segment), From: number(r.From), Until: number(r.Until)})
	}
	return ResetView{OperationID: reset.OperationID, Target: target, Ranges: ranges}
}

func (s *server) auditRoutes(mux *http.ServeMux) {
	mux.Handle("POST /audit/notes", endpoint(s.publishNote))
	mux.Handle("POST /audit/failing", endpoint(s.setFailing))
	mux.Handle("GET /audit/handled", endpoint(func(*http.Request) (int, any, error) {
		return http.StatusOK, s.audit.handledNotes(), nil
	}))
	mux.Handle("GET /audit/notified", endpoint(func(*http.Request) (int, any, error) {
		return http.StatusOK, s.audit.notifiedNotes(), nil
	}))
	mux.Handle("GET /audit/resets", endpoint(func(*http.Request) (int, any, error) {
		return http.StatusOK, s.audit.resetViews(), nil
	}))
}

// publishNote is POST /audit/notes: publishes the note with `at` now, keyed by its key; 202 with the note.
func (s *server) publishNote(r *http.Request) (int, any, error) {
	body, err := readBody(r)
	if err != nil {
		return 0, nil, err
	}
	var request struct {
		Key  *string `json:"key"`
		Text *string `json:"text"`
	}
	if err := json.Unmarshal(body, &request); err != nil {
		return 0, nil, badRequest("the body is no note: %v", err)
	}
	if request.Key == nil || strings.TrimSpace(*request.Key) == "" {
		return 0, nil, badRequest("key must not be blank")
	}
	if request.Text == nil {
		return 0, nil, badRequest("text is required")
	}
	note, err := s.publishAuditNote(r.Context(), *request.Key, *request.Text)
	if err != nil {
		return 0, nil, err
	}
	return http.StatusAccepted, note, nil
}

// publishAuditNote publishes an examples.AuditNote with `at` now, keyed by key: POST /audit/notes, and the built-in
// schedule.
func (s *server) publishAuditNote(ctx context.Context, key, text string) (AuditNote, error) {
	note := AuditNote{Key: key, Text: text, At: now()}
	if err := snodra.Publish(ctx, s.app.Events(), note, snodra.Key(note.Key)); err != nil {
		return AuditNote{}, err
	}
	return note, nil
}

// setFailing is POST /audit/failing?on=true|false; anything else is a 400 and leaves the switch as it was.
func (s *server) setFailing(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	switch p.get("on") {
	case "true":
		s.audit.setFailing(true)
	case "false":
		s.audit.setFailing(false)
	default:
		return 0, nil, badRequest("on must be true or false")
	}
	return http.StatusOK, map[string]bool{"failing": s.audit.isFailing()}, nil
}
