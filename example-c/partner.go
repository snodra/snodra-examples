package main

// The partner as payment gateway (contracts/partner.md): fake-partner's POST /jobs and GET /jobs/{jobId}, and the
// payment saga's two commands that call them, each an idempotent handler of this service.
//
// example-c sends the gateway no reply target: the partner notifies nobody, and the saga learns its answer by polling
// every job ("The gateway is polled" in README.md).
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

// Partner is a client of fake-partner.
type Partner struct {
	base   string
	client *http.Client
}

// newPartner is a client of the partner at base (PARTNER_URL).
func newPartner(base string) *Partner {
	base = strings.TrimRight(base, "/")
	transport := &http.Transport{
		DialContext:           (&net.Dialer{Timeout: partnerConnectTimeout}).DialContext,
		DisableKeepAlives:     true, // a fresh connection per call
		ResponseHeaderTimeout: partnerReadTimeout,
	}
	return &Partner{base: base, client: &http.Client{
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

// Submit posts the job {jobId, name}, with no reply target, under idempotencyKey (the partner prints once per key).
func (p *Partner) Submit(ctx context.Context, jobID, name, idempotencyKey string) error {
	body, err := json.Marshal(struct {
		JobID string `json:"jobId"`
		Name  string `json:"name"`
	}{jobID, name})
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
// of each is kept under the command's idempotency-key (`<sagaId>:<seq>`, from the saga relay), so a command the relay
// sends again after a success calls the partner no more and publishes nothing more.
func registerGateway(app *snodra.App, partner *Partner) error {
	return errors.Join(
		snodra.HandleIdempotentCommand(app, func(ctx context.Context, cmd SubmitToGateway) (snodra.Empty, error) {
			info, _ := snodra.MessageFrom(ctx)
			// The adapter refused a command without the header before this body runs.
			return snodra.Empty{}, partner.Submit(ctx, cmd.JobID, cmd.Customer, info.Headers["idempotency-key"])
		}),
		snodra.HandleIdempotentCommand(app, func(ctx context.Context, cmd PollGateway) (snodra.Empty, error) {
			job, found, err := partner.Status(ctx, cmd.JobID)
			if err != nil || !found || !job.done() {
				return snodra.Empty{}, err
			}
			answered := GatewayAnswered{PaymentID: cmd.JobID, Customer: job.Name}
			if err := snodra.Publish(ctx, app, answered, snodra.Key(answered.PaymentID)); err != nil {
				return snodra.Empty{}, snodra.Retryable(err)
			}
			return snodra.Empty{}, nil
		}),
	)
}
