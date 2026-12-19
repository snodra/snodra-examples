package main

// The payment saga payments.Payment (contracts/messages.md, "The story's sagas"): the partner, as payment gateway,
// authorizes or declines a payment.
//
// It starts on payments.PaymentRequested, associated by paymentId. It sends payments.SubmitToGateway (the job
// {jobId: paymentId, name: customer}, with this service's reply webhook and reply topic, contracts/partner.md),
// gives the gateway 30 seconds, and polls the job every 2 seconds (payments.PollGateway, attempt 1, 2, …) for a
// poll- customer only: the poll handler publishes payments.GatewayAnswered once the job is done, and a webhook-,
// topic- or unprefixed customer's answer arrives as GatewayAnswered by the webhook or the reply topic. Then:
//
//   - GatewayAnswered: payments.PaymentDeclined{DECLINED} for a declined- customer, else payments.PaymentAuthorized;
//     ends;
//   - the timeout: PaymentDeclined{TIMEOUT}; ends;
//   - a command given up for good (SagaCommandFailed): PaymentDeclined{the failure's name, UNKNOWN_OUTCOME for a
//     crash- job}; ends;
//   - payments.PaymentRefunded: ends, publishing nothing.
//
// The outcome is set in this instance's memory before the event is recorded (Payments.settle), so a command that
// follows the event never meets the old status; a REFUNDED payment is never overwritten, and the event is then not
// published. Two outcomes of one saga may race (an answer at the timeout, or with a failed command): the handling
// that meets the other's outcome in memory fails (errOutcomeTaken). The library attempts an event's handling twice in
// quick succession (a deadline's is left for its next claim), and by then finds the saga as the first one left it; an
// event's handling that loses both attempts is parked as a saga failure, and nothing is published for it. So the
// payment's status, its fact and its event always agree. A handler only records: no I/O, no lock held for long.
// Every command and event of a payment carries the order as routing key, except GatewayAnswered (keyed by paymentId).

import (
	"context"
	"log/slog"
	"strings"
	"time"

	snodra "github.com/snodra/snodra-messaging-go"
)

const (
	// paymentSaga is the saga's name.
	paymentSaga = "payments.Payment"
	// partnerTimeout is what the gateway has from the saga's start (PARTNER_TIMEOUT).
	partnerTimeout = 30 * time.Second
	// pollEvery is how often the saga polls the gateway (POLL_EVERY).
	pollEvery = 2 * time.Second
	// The saga's deadlines.
	gatewayTimeoutDeadline = "gateway-timeout"
	pollGatewayDeadline    = "poll-gateway"
	// reasonTimeout is the reason of a payment the gateway did not answer in time.
	reasonTimeout = "TIMEOUT"
	// reasonDeclined is the reason of a payment the gateway declined.
	reasonDeclined = "DECLINED"
	// pollPrefix is the customer prefix of a job the saga polls (contracts/partner.md, "How the partner answers").
	pollPrefix = "poll-"
)

// PaymentSagaState is the saga's state, stored as JSON: the payment, and how many polls it sent.
type PaymentSagaState struct {
	PaymentID string `json:"paymentId"`
	OrderID   string `json:"orderId"`
	Customer  string `json:"customer"`
	Amount    int64  `json:"amount"`
	Polls     int64  `json:"polls"`
}

// registerPaymentSaga registers the saga on app; its outcomes are set on payments.
func registerPaymentSaga(app *snodra.App, payments *Payments) error {
	return snodra.HandleSaga(app, paymentSaga, paymentSagaDefinition(payments))
}

// paymentSagaDefinition is the saga's definition, shared by the app and the unit test's saga fixture.
func paymentSagaDefinition(payments *Payments) func(*snodra.SagaDefinition[PaymentSagaState]) {
	saga := paymentSagaHandlers{payments: payments}
	return func(d *snodra.SagaDefinition[PaymentSagaState]) {
		d.StartOn(snodra.StartedOn(
			snodra.Associate("paymentId", func(e PaymentRequested) string { return e.PaymentID }), saga.started))
		d.On(snodra.HandledOn(
			snodra.Associate("paymentId", func(e GatewayAnswered) string { return e.PaymentID }), saga.answered).
			Ending())
		d.On(snodra.HandledOn(
			snodra.Associate("paymentId", func(e PaymentRefunded) string { return e.PaymentID }), saga.refunded).
			Ending())
		d.OnDeadline(snodra.Deadline(pollGatewayDeadline, saga.poll))
		d.OnDeadline(snodra.Deadline(gatewayTimeoutDeadline, saga.timedOut).Ending())
		d.OnCommandFailed(snodra.CommandFailed(saga.failed))
	}
}

// paymentSagaHandlers are the saga's handlers on the instance's payments.
type paymentSagaHandlers struct {
	payments *Payments
}

func (h paymentSagaHandlers) started(_ context.Context, saga *snodra.SagaContext, state *PaymentSagaState,
	e PaymentRequested) error {
	*state = PaymentSagaState{PaymentID: e.PaymentID, OrderID: e.OrderID, Customer: e.Customer, Amount: e.Amount}
	if err := saga.Send(SubmitToGateway{JobID: e.PaymentID, Customer: e.Customer}, e.OrderID); err != nil {
		return err
	}
	if _, err := saga.Deadlines().Schedule(partnerTimeout, gatewayTimeoutDeadline, nil); err != nil {
		return err
	}
	if !strings.HasPrefix(e.Customer, pollPrefix) {
		return nil
	}
	_, err := saga.Deadlines().Schedule(pollEvery, pollGatewayDeadline, nil)
	return err
}

// poll sends the next poll and schedules the one after it.
func (h paymentSagaHandlers) poll(_ context.Context, saga *snodra.SagaContext, state *PaymentSagaState, _ any) error {
	state.Polls++
	if err := saga.Send(PollGateway{JobID: state.PaymentID, Attempt: state.Polls}, state.OrderID); err != nil {
		return err
	}
	_, err := saga.Deadlines().Schedule(pollEvery, pollGatewayDeadline, nil)
	return err
}

func (h paymentSagaHandlers) answered(_ context.Context, saga *snodra.SagaContext, state *PaymentSagaState,
	e GatewayAnswered) error {
	if strings.HasPrefix(e.Customer, declinedPrefix) {
		return h.decline(saga, state, reasonDeclined)
	}
	at, ok, err := h.payments.settle(state.PaymentID, statusAuthorized, "")
	if err != nil {
		return err
	}
	if !ok {
		slog.Info("the gateway authorized a payment that is no longer pending: nothing is published",
			"payment", state.PaymentID)
		return nil
	}
	return saga.Publish(PaymentAuthorized{PaymentID: state.PaymentID, OrderID: state.OrderID, Amount: state.Amount,
		At: at}, state.OrderID)
}

func (h paymentSagaHandlers) timedOut(_ context.Context, saga *snodra.SagaContext, state *PaymentSagaState,
	_ any) error {
	return h.decline(saga, state, reasonTimeout)
}

func (h paymentSagaHandlers) failed(_ context.Context, saga *snodra.SagaContext, state *PaymentSagaState,
	failed snodra.SagaCommandFailed) error {
	saga.End()
	return h.decline(saga, state, string(failed.Reason))
}

// refunded ends the saga: a refunded payment is never authorized or declined.
func (h paymentSagaHandlers) refunded(context.Context, *snodra.SagaContext, *PaymentSagaState,
	PaymentRefunded) error {
	return nil
}

// decline sets the payment DECLINED with reason and records payments.PaymentDeclined, unless the payment is unknown
// or REFUNDED; another outcome already set fails the handling (errOutcomeTaken).
func (h paymentSagaHandlers) decline(saga *snodra.SagaContext, state *PaymentSagaState, reason string) error {
	at, ok, err := h.payments.settle(state.PaymentID, statusDeclined, reason)
	if err != nil {
		return err
	}
	if !ok {
		slog.Info("a payment that is no longer pending is not declined: nothing is published",
			"payment", state.PaymentID, "reason", reason)
		return nil
	}
	return saga.Publish(PaymentDeclined{PaymentID: state.PaymentID, OrderID: state.OrderID, Reason: reason, At: at},
		state.OrderID)
}
