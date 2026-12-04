// example-c, the Go example service of the Snodra examples, on the library github.com/snodra/snodra-messaging-go:
// the dice toy (dice.go), its share of the shared queries (shared.go), the events it sees (events.go) and the audit
// (audit.go, deadletters.go); in the order story, the payments (payments.go), the payment saga (payment_saga.go) on
// the partner as payment gateway (partner.go) and the order facts (facts.go); with the HTTP API every example service
// serves (http.go, ring.go) and the built-in schedule that calls it (schedule.go). Kafka is its event store (and carries
// its partner reply topic); PostgreSQL, through the SQL store add-on, its message store (the outbox, the processed
// events, the dead letters and the processor control).
package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	snodra "github.com/snodra/snodra-messaging-go"
	"github.com/snodra/snodra-messaging-go/kafka"
	"github.com/snodra/snodra-messaging-go/sql"
)

func main() {
	// The image's health check: the binary asks its own GET /info (the image has no shell and no curl).
	if len(os.Args) > 1 && os.Args[1] == "--health-check" {
		port := os.Getenv("SERVER_PORT")
		if port == "" {
			port = "8093"
		}
		if err := healthCheck("http://127.0.0.1:" + port); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		return
	}
	// The schedule's settings first: a wrong value stops the service with one line, `<VARIABLE>: <what is wrong>`.
	schedule, err := scheduleSettingsFromEnv()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, schedule); err != nil {
		slog.Error("example-c stopped", "error", err)
		os.Exit(1)
	}
}

// healthCheck is nil when GET <base>/info answers 200.
func healthCheck(base string) error {
	client := http.Client{Timeout: 3 * time.Second}
	response, err := client.Get(base + "/info")
	if err != nil {
		return err
	}
	_ = response.Body.Close()
	if response.StatusCode != http.StatusOK {
		return fmt.Errorf("GET /info answered %d", response.StatusCode)
	}
	return nil
}

func run(ctx context.Context, schedule ScheduleSettings) error {
	settings, err := settingsFromEnv()
	if err != nil {
		return err
	}
	// Before the app: the library's instrumentation records on the meter provider installed here.
	instrumentation, stopMetrics, err := initMetrics(ctx, settings.Service, settings.Instance, settings.OTLPEndpoint)
	if err != nil {
		return fmt.Errorf("metrics: %w", err)
	}

	// The message store: the service's own PostgreSQL database; Start applies its schema.
	storeConfig := sql.FromEnv()
	storeConfig.URL = settings.DatabaseURL
	store, err := sql.New(storeConfig)
	if err != nil {
		return fmt.Errorf("the message store: %w", err)
	}
	defer func() { _ = store.Close() }()
	// The event store: Kafka.
	events, err := kafka.New(kafka.FromEnv())
	if err != nil {
		return fmt.Errorf("the event store: %w", err)
	}
	defer func() { _ = events.Close() }()
	// The partner's reply topic: a source of its own, read beside the service's event store (contracts/partner.md).
	partnerTopic, err := kafka.NewExternalSource(partnerSource, settings.Service, kafka.ExternalSourceConfig{
		Topic: settings.PartnerTopic,
	})
	if err != nil {
		return fmt.Errorf("the partner's topic: %w", err)
	}
	defer func() { _ = partnerTopic.Close() }()

	options := []snodra.Option{
		snodra.Service(settings.Service),
		snodra.FromEnv(),
		snodra.WithStore(store),
		snodra.WithEventStore(events),
		snodra.ExternalSource(partnerSource, partnerTopic, translatePartner),
	}
	if instrumentation != nil {
		options = append(options, snodra.Telemetry(instrumentation))
	}
	app, err := snodra.New(options...)
	if err != nil {
		return err
	}

	s := &server{
		settings: settings,
		app:      app,
		dice:     newDice(app),
		shared:   newShared(settings.Service, settings.Instance),
		seen:     newEventsSeen(),
		audit:    newAudit(),
		letters:  newHubControl(settings.HubHTTPURLs, settings.HubTokenFile, settings.Service),
		schedule: newSchedule(schedule),
		payments: newPayments(),
		partner:  newPartner(settings.PartnerURL, settings.PartnerReplyWebhook, settings.PartnerTopic),
	}
	if err := errors.Join(
		registerDice(app, s.dice),
		registerShared(app, s.shared),
		registerEvents(app, s.seen, s.payments),
		registerAudit(app, s.audit),
		registerPayments(app, s.payments),
		registerGateway(app, s.partner),
		registerPaymentSaga(app, s.payments),
		registerFacts(app, settings.Service, settings.Instance, s.payments),
	); err != nil {
		return err
	}
	if err := app.Start(ctx); err != nil {
		return err
	}

	httpServer := &http.Server{
		Addr:              net.JoinHostPort("", strconv.Itoa(settings.Port)),
		Handler:           newRouter(s),
		ReadHeaderTimeout: 10 * time.Second,
	}
	served := make(chan error, 1)
	go func() { served <- httpServer.ListenAndServe() }()
	slog.Info("HTTP", "port", settings.Port, "neighbour", settings.Neighbour)

	go func() {
		ready, cancel := context.WithTimeout(ctx, 30*time.Second)
		defer cancel()
		if err := app.Ready(ready); err != nil && ctx.Err() == nil {
			slog.Warn("no hub confirmed the registration within 30 s; still trying in the background")
		}
	}()

	// The built-in schedule: it waits for the hub's confirmation of the registration itself.
	scheduling, stopSchedule := context.WithCancel(ctx)
	defer stopSchedule()
	scheduled := make(chan struct{})
	go func() {
		defer close(scheduled)
		s.runSchedule(scheduling)
	}()

	var failure error
	select {
	case <-ctx.Done():
	case err := <-served:
		failure = fmt.Errorf("the HTTP server: %w", err)
	}
	slog.Info("shutting down")
	// Before the app shuts down: the round in flight ends with its context, nothing is logged for it.
	stopSchedule()
	<-scheduled
	stopping, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	_ = httpServer.Shutdown(stopping)
	if err := app.Shutdown(stopping); err != nil {
		slog.Warn("the app's shutdown", "error", err)
	}
	if err := stopMetrics(stopping); err != nil {
		slog.Warn("the metrics' shutdown", "error", err)
	}
	return failure
}
