package main

// The partner as payment gateway (contracts/partner.md): fake-partner's POST /jobs and GET /jobs/{jobId}, the
// payment saga's two commands that call them (each an idempotent handler of this service), and the partner's answers:
// its webhook (POST /partner/webhook) and its reply topic (the external source partner), both de-duplicated by the
// notification's deliveryId.
//
// Every job names this service's own webhook and reply topic, so the partner answers a webhook-, topic- or unprefixed
// customer by the webhook or the topic; a poll- job is polled every 2 seconds ("The gateway's answer" in README.md).
//
// The partner's errors, as the saga relay reads them (contracts/partner.md, "The saga's side"): a connection never
// made, a 5xx or a 429 are retryable (the relay sends the command again later); a connection that broke after the job
// went out leaves the outcome unknown (the saga is told UNKNOWN_OUTCOME); another 4xx is a permanent failure (FAILED).
// A failed poll is always retryable. Each call has a connection of its own, 3 seconds to connect and 5 to read.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/url"
	"strings"
	"sync/atomic"
	"time"

	snodra "github.com/snodra/snodra-messaging-go"
)

const (
	partnerConnectTimeout = 3 * time.Second
	partnerReadTimeout    = 5 * time.Second
	// jobDone is the status of a job the partner has printed: for the gateway, answered.
	jobDone = "DONE"
)

// partnerSource is the external source of the partner's notifications, on the webhook and the reply topic alike.
const partnerSource = "partner"

// maxPartnerWebhookBody is the most of a partner webhook body the service keeps in memory. A larger request is
// refused before it is verified or decoded: a truncated body must never look like the whole one.
const maxPartnerWebhookBody = 1 << 20

// Partner is a client of fake-partner.
type Partner struct {
	base         string
	replyWebhook string
	replyTopic   string
	client       *http.Client
}

// newPartner is a client of the partner at base (PARTNER_URL); replyWebhook and replyTopic are this service's own,
// sent with every job (PARTNER_REPLY_WEBHOOK, PARTNER_TOPIC).
func newPartner(base, replyWebhook, replyTopic string) *Partner {
	base = strings.TrimRight(base, "/")
	transport := &http.Transport{
		DialContext:           (&net.Dialer{Timeout: partnerConnectTimeout}).DialContext,
		DisableKeepAlives:     true, // a fresh connection per call
		ResponseHeaderTimeout: partnerReadTimeout,
	}
	return &Partner{base: base, replyWebhook: replyWebhook, replyTopic: replyTopic, client: &http.Client{
		Transport: transport,
		Timeout:   partnerConnectTimeout + partnerReadTimeout,
	}}
}

// PartnerJob is the partner's view of a job (GET /jobs/{jobId}).
type PartnerJob struct {
	JobID  string `json:"jobId"`
	Name   string `json:"name"`
	Status string `json:"status"`
}

// done says whether the partner has answered the job.
func (j PartnerJob) done() bool { return j.Status == jobDone }

// PartnerNotification is what the partner tells this service when a job is answered, on the webhook and on the topic
// alike (contracts/partner.md, "The notification").
type PartnerNotification struct {
	DeliveryID string `json:"deliveryId"`
	JobID      string `json:"jobId"`
	Name       string `json:"name"`
}

// answered is the saga's event for the notification.
func (n PartnerNotification) answered() GatewayAnswered {
	return GatewayAnswered{PaymentID: n.JobID, Customer: n.Name}
}

// notificationOf decodes a partner notification; one that is none is invalid (skipped at once on the topic, a 400 on
// the webhook).
func notificationOf(payload []byte) (PartnerNotification, error) {
	var n PartnerNotification
	if err := json.Unmarshal(payload, &n); err != nil {
		return PartnerNotification{}, fmt.Errorf("%w: not a partner notification: %v", snodra.ErrInvalid, err)
	}
	if strings.TrimSpace(n.DeliveryID) == "" || strings.TrimSpace(n.JobID) == "" || strings.TrimSpace(n.Name) == "" {
		return PartnerNotification{}, fmt.Errorf("%w: the notification needs a deliveryId, a jobId and a name", snodra.ErrInvalid)
	}
	return n, nil
}

// translatePartner turns a record of the partner topic into the saga's GatewayAnswered event. The notification's
// deliveryId is the de-duplication key, the same the webhook uses, so one delivery applies once whichever way it comes.
func translatePartner(record snodra.ExternalRecord) (*snodra.TranslatedEvent, error) {
	n, err := notificationOf(record.Payload)
	if err != nil {
		return nil, err
	}
	return &snodra.TranslatedEvent{Event: n.answered(), DedupeKey: n.DeliveryID}, nil
}

// partnerRoutes registers the partner's webhook (contracts/http.md, "Partner sagas").
func (s *server) partnerRoutes(mux *http.ServeMux) {
	mux.HandleFunc("POST /partner/webhook", s.partnerWebhook)
}

// webhookNotification is the partner webhook's verdict, after the raw body is read as a whole: the notification, or
// the status to answer. A body over maxPartnerWebhookBody is 413 before the signature is checked or anything is
// dispatched.
func (s *server) webhookNotification(r *http.Request) (PartnerNotification, int) {
	body, err := io.ReadAll(io.LimitReader(r.Body, maxPartnerWebhookBody+1))
	if err != nil {
		return PartnerNotification{}, http.StatusBadRequest
	}
	if len(body) > maxPartnerWebhookBody {
		return PartnerNotification{}, http.StatusRequestEntityTooLarge
	}
	if !snodra.VerifyWebhook(s.settings.PartnerWebhookSecret, "", r.Header, body) {
		return PartnerNotification{}, http.StatusUnauthorized
	}
	notification, err := notificationOf(body)
	if err != nil {
		return PartnerNotification{}, http.StatusBadRequest
	}
	return notification, http.StatusOK
}

// partnerWebhook is the partner's webhook: the whole raw body is verified against the shared secret before it is read
// as a notification, then the notification goes to the library's ingress, which applies a delivery once by its
// deliveryId (the source partner, shared with the topic). No body: 200 for a new and a repeated delivery, 401 for a
// missing or wrong secret or signature, 400 for a body that is no notification, 413 for a body over the limit, 500 for
// any other failure (the partner retries).
func (s *server) partnerWebhook(w http.ResponseWriter, r *http.Request) {
	notification, status := s.webhookNotification(r)
	if status != http.StatusOK {
		w.WriteHeader(status)
		return
	}
	if _, err := snodra.AcceptExternal(r.Context(), s.app, partnerSource, notification.DeliveryID,
		notification.answered()); err != nil {
		slog.Warn("the partner's webhook delivery failed; the partner will retry", "delivery", notification.DeliveryID,
			"error", err)
		w.WriteHeader(http.StatusInternalServerError)
		return
	}
	w.WriteHeader(http.StatusOK)
}

// Submit posts the job {jobId, name, replyWebhook, replyTopic} under idempotencyKey (the partner prints once per key).
func (p *Partner) Submit(ctx context.Context, jobID, name, idempotencyKey string) error {
	body, err := json.Marshal(struct {
		JobID        string `json:"jobId"`
		Name         string `json:"name"`
		ReplyWebhook string `json:"replyWebhook"`
		ReplyTopic   string `json:"replyTopic"`
	}{jobID, name, p.replyWebhook, p.replyTopic})
	if err != nil {
		return err
	}
	request, err := http.NewRequest(http.MethodPost, p.base+"/jobs", bytes.NewReader(body))
	if err != nil {
		return fmt.Errorf("the partner's address: %w", err)
	}
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("Idempotency-Key", idempotencyKey)

	// Whether the request went out decides what a broken connection means.
	var wrote atomic.Bool
	trace := &httptrace.ClientTrace{WroteRequest: func(info httptrace.WroteRequestInfo) {
		if info.Err == nil {
			wrote.Store(true)
		}
	}}
	response, err := p.client.Do(request.WithContext(httptrace.WithClientTrace(ctx, trace)))
	if err != nil {
		if wrote.Load() {
			return snodra.UnknownOutcome(fmt.Errorf("the job %s went out and no answer came: %w", jobID, err))
		}
		return snodra.Retryable(fmt.Errorf("the job %s did not reach the partner: %w", jobID, err))
	}
	defer func() { _ = response.Body.Close() }()
	text, _ := io.ReadAll(io.LimitReader(response.Body, 1024))
	switch status := response.StatusCode; {
	case status >= 200 && status < 300:
		return nil
	case status == http.StatusTooManyRequests || status >= 500:
		return snodra.Retryable(fmt.Errorf("the partner answered the job %s %d: %s", jobID, status, text))
	default:
		return fmt.Errorf("the partner refused the job %s, %d: %s", jobID, status, text)
	}
}

// Status is the partner's view of the job jobID; found is false when the partner does not know it (404). Every
// failure is retryable.
func (p *Partner) Status(ctx context.Context, jobID string) (job PartnerJob, found bool, err error) {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, p.base+"/jobs/"+url.PathEscape(jobID), nil)
	if err != nil {
		return PartnerJob{}, false, snodra.Retryable(fmt.Errorf("the partner's address: %w", err))
	}
	response, err := p.client.Do(request)
	if err != nil {
		return PartnerJob{}, false, snodra.Retryable(fmt.Errorf("polling the job %s: %w", jobID, err))
	}
	defer func() { _ = response.Body.Close() }()
	switch response.StatusCode {
	case http.StatusOK:
	case http.StatusNotFound:
		return PartnerJob{}, false, nil
	default:
		return PartnerJob{}, false, snodra.Retryable(fmt.Errorf("polling the job %s: the partner answered %d", jobID,
			response.StatusCode))
	}
	if err := json.NewDecoder(io.LimitReader(response.Body, 64<<10)).Decode(&job); err != nil {
		return PartnerJob{}, false, snodra.Retryable(fmt.Errorf("polling the job %s: %w", jobID, err))
	}
	return job, true, nil
}

// registerGateway registers the payment saga's two partner commands as idempotent handlers: the external-call record
// of the submit is kept under the command's idempotency-key (`<sagaId>:<seq>`, from the saga relay), and the poll's
// under `poll:<jobId>:<attempt>`, so a command the relay sends again after a success calls the partner no more and
// publishes nothing more.
func registerGateway(app *snodra.App, partner *Partner) error {
	return errors.Join(
		snodra.IdempotentCommandHandler(app, func(ctx context.Context, cmd SubmitToGateway) (snodra.Empty, error) {
			info, _ := snodra.MessageFrom(ctx)
			// The adapter refused a command without the header before this body runs.
			return snodra.Empty{}, partner.Submit(ctx, cmd.JobID, cmd.Customer, info.Headers["idempotency-key"])
		}),
		snodra.IdempotentCommandHandler(app, func(ctx context.Context, cmd PollGateway) (snodra.Empty, error) {
			job, found, err := partner.Status(ctx, cmd.JobID)
			if err != nil || !found || !job.done() {
				return snodra.Empty{}, err
			}
			answered := GatewayAnswered{PaymentID: cmd.JobID, Customer: job.Name}
			if err := snodra.Publish(ctx, app.Events(), answered, snodra.Key(answered.PaymentID)); err != nil {
				return snodra.Empty{}, snodra.Retryable(err)
			}
			return snodra.Empty{}, nil
		}, snodra.IdempotencyKey(func(cmd PollGateway, _ snodra.MessageInfo) string {
			return fmt.Sprintf("poll:%s:%d", cmd.JobID, cmd.Attempt)
		})),
	)
}
