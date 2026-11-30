package main

// The built-in schedule (contracts/http.md, "GET /schedule"): while it is on, once registered with a hub, this instance
// runs a round after a wait drawn uniformly between the bounds (from a generator seeded with its instance's host name),
// again and again. A round calls the same functions the HTTP endpoints call, in the contract's order, and goes on after
// a failed step; it logs one line.
//
// | Variable | Default | Meaning |
// |---|---|---|
// | EXAMPLES_SCHEDULE | on | on or off |
// | EXAMPLES_SCHEDULE_MIN | 30s | the shortest wait before a round: a whole number followed by ms, s or m |
// | EXAMPLES_SCHEDULE_MAX | 60s | the longest, not below the shortest |

import (
	"context"
	"fmt"
	"hash/fnv"
	"log/slog"
	"math/rand/v2"
	"net/http"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	// subscribeTimeout is how long counter.subscribe waits for the initial result, and then for the update of its own
	// increment.
	subscribeTimeout = 5 * time.Second
	// registrationWait is how long one wait for the hub's confirmation of the registration lasts before the next.
	registrationWait = 5 * time.Second
	// storyAmount is the amount story.command asks to authorize: one unit at the story's unit price.
	storyAmount = 10
)

// ScheduleSettings are the schedule's settings; MinText and MaxText are the bounds as given, which GET /schedule shows.
type ScheduleSettings struct {
	Enabled          bool
	Min, Max         time.Duration
	MinText, MaxText string
}

// scheduleSettingsFromEnv reads the process environment.
func scheduleSettingsFromEnv() (ScheduleSettings, error) {
	return scheduleSettingsFrom(os.Getenv)
}

var durationPattern = regexp.MustCompile(`^([0-9]+)(ms|s|m)$`)

// scheduleSettingsFrom reads the settings through lookup; a blank variable counts as unset. A wrong value is an error
// whose text is "<VARIABLE>: <what is wrong>".
func scheduleSettingsFrom(lookup func(string) string) (ScheduleSettings, error) {
	value := func(name, fallback string) string {
		if v := strings.TrimSpace(lookup(name)); v != "" {
			return v
		}
		return fallback
	}
	switched := value("EXAMPLES_SCHEDULE", "on")
	if switched != "on" && switched != "off" {
		return ScheduleSettings{}, fmt.Errorf("EXAMPLES_SCHEDULE: %q is neither on nor off", switched)
	}
	s := ScheduleSettings{
		Enabled: switched == "on",
		MinText: value("EXAMPLES_SCHEDULE_MIN", "30s"),
		MaxText: value("EXAMPLES_SCHEDULE_MAX", "60s"),
	}
	var err error
	if s.Min, err = scheduleDuration("EXAMPLES_SCHEDULE_MIN", s.MinText); err != nil {
		return ScheduleSettings{}, err
	}
	if s.Max, err = scheduleDuration("EXAMPLES_SCHEDULE_MAX", s.MaxText); err != nil {
		return ScheduleSettings{}, err
	}
	if s.Min > s.Max {
		return ScheduleSettings{}, fmt.Errorf("EXAMPLES_SCHEDULE_MIN: %s is greater than EXAMPLES_SCHEDULE_MAX (%s)",
			s.MinText, s.MaxText)
	}
	return s, nil
}

// scheduleDuration is text as a duration: a whole number followed by ms, s or m.
func scheduleDuration(name, text string) (time.Duration, error) {
	match := durationPattern.FindStringSubmatch(text)
	if match == nil {
		return 0, fmt.Errorf("%s: %q is not a duration (a whole number followed by ms, s or m)", name, text)
	}
	unit := map[string]time.Duration{"ms": time.Millisecond, "s": time.Second, "m": time.Minute}[match[2]]
	amount, err := strconv.ParseInt(match[1], 10, 64)
	if err != nil || amount > int64(time.Duration(1<<63-1)/unit) {
		return 0, fmt.Errorf("%s: %q is too large", name, text)
	}
	return time.Duration(amount) * unit, nil
}

// ScheduleView is GET /schedule's answer: the settings, the rounds run so far, and the last one (null before the
// first).
type ScheduleView struct {
	Enabled bool       `json:"enabled"`
	Min     string     `json:"min"`
	Max     string     `json:"max"`
	Rounds  int64      `json:"rounds"`
	Last    *RoundView `json:"last"`
}

// RoundView is one round: its number, when it started, ok when every step was ok (else failed), and its steps in order.
type RoundView struct {
	Round   int64      `json:"round"`
	At      string     `json:"at"`
	Outcome string     `json:"outcome"`
	Steps   []StepView `json:"steps"`
}

// StepView is one step of a round: its name, whether it was ok, and what went wrong (text, null when ok).
type StepView struct {
	Step  string  `json:"step"`
	OK    bool    `json:"ok"`
	Error *string `json:"error"`
}

// Schedule is the schedule's settings and what it has done.
type Schedule struct {
	settings ScheduleSettings
	mu       sync.Mutex
	view     ScheduleView
}

func newSchedule(settings ScheduleSettings) *Schedule {
	return &Schedule{settings: settings, view: ScheduleView{
		Enabled: settings.Enabled, Min: settings.MinText, Max: settings.MaxText,
	}}
}

func (s *Schedule) snapshot() ScheduleView {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.view
}

func (s *Schedule) record(round RoundView) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.view.Rounds = round.Round
	s.view.Last = &round
}

// newRun is a run: 6 lower-case hex characters from the default (OS-seeded) random source, never from the schedule's
// generator (seeded by host name, it would repeat after a restart).
func newRun() string {
	return fmt.Sprintf("%06x", rand.Uint32()&0xffffff)
}

// roundValue is the value v of round r of the run run: <service>-<run>-r<r>.
func roundValue(service, run string, r int64) string {
	return fmt.Sprintf("%s-%s-r%d", service, run, r)
}

// toyValue is the toy command's value in round r, whose value is v: on the services with a partner saga (example-a,
// example-b) the prefix makes the partner answer by webhook, by polling or on the topic in turn; elsewhere v as it is.
func toyValue(service, v string, r int64) string {
	if service != "example-a" && service != "example-b" {
		return v
	}
	switch r % 4 {
	case 0:
		return "webhook-" + v
	case 1:
		return "poll-" + v
	case 2:
		return "topic-" + v
	default:
		return v
	}
}

// storyValue is the story's value in round r, whose value is v: the prefix makes the partner answer by webhook, by
// polling or on the topic in turn, v as it is every fourth round.
func storyValue(v string, r int64) string {
	switch r % 4 {
	case 0:
		return "webhook-" + v
	case 1:
		return "poll-" + v
	case 2:
		return "topic-" + v
	default:
		return v
	}
}

func (s *server) scheduleRoutes(mux *http.ServeMux) {
	mux.Handle("GET /schedule", endpoint(func(*http.Request) (int, any, error) {
		return http.StatusOK, s.schedule.snapshot(), nil
	}))
}

// runSchedule runs the schedule until ctx ends: nothing when it is off; else, once a hub has confirmed the registration,
// a round after each wait. A round that ctx ends is neither recorded nor logged.
func (s *server) runSchedule(ctx context.Context) {
	settings := s.schedule.settings
	if !settings.Enabled {
		return
	}
	for registered := false; !registered; {
		ready, cancel := context.WithTimeout(ctx, registrationWait)
		registered = s.app.Ready(ready) == nil
		if !registered {
			<-ready.Done() // an answer before the wait is over (a refusal) is asked again only after it
		}
		cancel()
		if ctx.Err() != nil {
			return
		}
	}
	hash := fnv.New64a()
	_, _ = hash.Write([]byte(s.settings.Instance))
	seed := hash.Sum64()
	generator := rand.New(rand.NewPCG(seed, seed))
	span := int64(settings.Max - settings.Min)
	run := newRun()
	for r := int64(1); ; r++ {
		wait := settings.Min + time.Duration(generator.Int64N(span+1))
		select {
		case <-ctx.Done():
			return
		case <-time.After(wait):
		}
		round := s.round(ctx, run, r)
		if ctx.Err() != nil {
			return
		}
		var failed []string
		for _, step := range round.Steps {
			if !step.OK {
				failed = append(failed, step.Step)
			}
		}
		slog.Info(fmt.Sprintf("schedule round=%d outcome=%s failed=%s", r, round.Outcome, strings.Join(failed, ",")))
		s.schedule.record(round)
	}
}

// stepView is a step's outcome as GET /schedule shows it.
func stepView(name string, err error) StepView {
	if err == nil {
		return StepView{Step: name, OK: true}
	}
	api := toAPIError(err)
	text := api.Code + ": " + api.Message
	return StepView{Step: name, Error: &text}
}

// round is round r of the run run: every step in order, with v = <service>-<run>-r<r>.
func (s *server) round(ctx context.Context, run string, r int64) RoundView {
	at := now()
	service := s.settings.Service
	v := roundValue(service, run, r)
	var steps []StepView
	step := func(name string, call func() error) { steps = append(steps, stepView(name, call())) }
	paymentID := paymentIDPrefix + v
	step("story.command", func() error {
		cmd := AuthorizePayment{PaymentID: paymentID, OrderID: v, Customer: storyValue(v, r), Amount: storyAmount}
		_, err := s.callAuthorize(ctx, cmd)
		return err
	})
	step("story.query", func() error {
		payment, err := s.callGetPayment(ctx, paymentID)
		if err == nil && payment.Status == statusUnknown {
			err = notFound("no payment %s", paymentID)
		}
		return err
	})
	step("toy.command", func() error { _, err := s.callToyCommand(ctx, toyValue(service, v, r)); return err })
	step("toy.query", func() error { _, err := s.callToyQuery(ctx, v); return err })
	step("ring.command", func() error { _, err := s.callRingCommand(ctx, v); return err })
	step("ring.query", func() error { _, err := s.callRingQuery(ctx, v); return err })
	step("inventory.scatter", func() error { _, err := s.scatter(ctx, "widget", 0); return err })
	step("facts.scatter", func() error { _, err := s.orderFacts(ctx, v); return err })
	step("rows.stream", func() error {
		_, err := s.collectRows(ctx, RowsRequest{Count: 20, Credit: 8})
		return err
	})
	step("counter.subscribe", func() error {
		watch, err := s.watchCounter(ctx, v, 1, subscribeTimeout, func() { s.shared.increment(v) })
		if err != nil {
			return err
		}
		for _, update := range watch.Updates {
			if update.Service == service && update.Instance == s.settings.Instance {
				return nil
			}
		}
		return &apiError{Status: http.StatusGatewayTimeout, Code: "TIMEOUT",
			Message: "no update of its own increment within " + subscribeTimeout.String()}
	})
	step("audit.note", func() error {
		text := v
		if r%6 == 0 {
			text = "fail-" + v
		}
		_, err := s.publishAuditNote(ctx, v, text)
		return err
	})
	outcome := "ok"
	for _, step := range steps {
		if !step.OK {
			outcome = "failed"
		}
	}
	return RoundView{Round: r, At: at, Outcome: outcome, Steps: steps}
}
