package main

// The payments example-c owns in the order story (contracts/messages.md, "Payments (example-c)"; contracts/http.md,
// "The story"): the in-memory payments of this instance, the handlers of the three commands and the three queries,
// and their HTTP endpoints.
//
// A command changes the state under the lock, then publishes outside it (the outbox is a database write): when the
// publish fails, the change is taken back, so the command fails as a whole and a repeat finds the state it found. It
// fails with the library's retryable marker (snodra.Retryable): a saga's relay sends it again; an HTTP caller gets
// the handler error.
// Every status change is emitted to the WatchPayment subscriptions, under the lock (an emit never waits for a hub
// stream), so they see the changes in order; a change of a flag alone emits nothing.

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"strings"
	"sync"

	snodra "github.com/snodra/snodra-messaging-go"
)

const (
	// declinedPrefix: the gateway declines the payment of such a customer.
	declinedPrefix = "declined-"
	// nocapturePrefix: payments.CapturePayment fails for such a customer.
	nocapturePrefix = "nocapture-"
	// paymentIDPrefix makes a payment's id from its order's: pay-<orderId>.
	paymentIDPrefix = "pay-"
)

// paymentEmitter hands a payment's change to the WatchPayment subscriptions this instance serves: snodra.Updates.
type paymentEmitter interface {
	Emit(match func(WatchPayment) bool, update Payment) int
}

// paymentFact is a Fact of an order, with the payment it is about.
type paymentFact struct {
	paymentID string
	Fact
}

// Payments is this instance's payments, in memory.
type Payments struct {
	mu       sync.Mutex
	payments map[string]*Payment
	ids      []string                 // the payment ids, in the order they were recorded
	history  map[string][]paymentFact // by orderId, oldest first
	// updates reaches the open WatchPayment subscriptions (nil until the handlers are registered).
	updates paymentEmitter
}

func newPayments() *Payments {
	return &Payments{payments: map[string]*Payment{}, history: map[string][]paymentFact{}}
}

// emitLocked emits payment to the subscriptions of its id.
func (p *Payments) emitLocked(payment Payment) {
	if p.updates != nil {
		p.updates.Emit(func(q WatchPayment) bool { return q.PaymentID == payment.PaymentID }, payment)
	}
}

// addFactLocked records that the event typ of the payment was published at at.
func (p *Payments) addFactLocked(payment *Payment, typ, at string) {
	p.history[payment.OrderID] = append(p.history[payment.OrderID],
		paymentFact{paymentID: payment.PaymentID, Fact: Fact{Type: typ, At: at}})
}

// removeFactLocked takes back the fact typ of the payment at at.
func (p *Payments) removeFactLocked(payment *Payment, typ, at string) {
	p.history[payment.OrderID] = slices.DeleteFunc(p.history[payment.OrderID], func(f paymentFact) bool {
		return f.paymentID == payment.PaymentID && f.Type == typ && f.At == at
	})
}

// authorize records the payment PENDING; recorded is false for a paymentId already known, whose current status is
// the reply.
func (p *Payments) authorize(cmd AuthorizePayment) (reply PaymentStatus, recorded bool) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if known, ok := p.payments[cmd.PaymentID]; ok {
		return PaymentStatus{PaymentID: known.PaymentID, Status: known.Status}, false
	}
	payment := &Payment{PaymentID: cmd.PaymentID, OrderID: cmd.OrderID, Customer: cmd.Customer, Amount: cmd.Amount,
		Status: statusPending}
	p.payments[cmd.PaymentID] = payment
	p.ids = append(p.ids, cmd.PaymentID)
	p.emitLocked(*payment)
	return PaymentStatus{PaymentID: cmd.PaymentID, Status: statusPending}, true
}

// forget takes back the authorize of id, while the payment is still PENDING: its PaymentRequested was not published.
func (p *Payments) forget(id string) {
	p.mu.Lock()
	defer p.mu.Unlock()
	payment, ok := p.payments[id]
	if !ok || payment.Status != statusPending {
		return
	}
	delete(p.payments, id)
	p.ids = slices.DeleteFunc(p.ids, func(known string) bool { return known == id })
	p.emitLocked(Payment{PaymentID: id, Status: statusUnknown})
}

// capture makes an AUTHORIZED payment CAPTURED and returns the event to publish; a CAPTURED payment is unchanged
// (no event). It fails for an unknown payment, any other status, and a customer that starts with nocapture-.
func (p *Payments) capture(id string) (PaymentStatus, *PaymentCaptured, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	payment, ok := p.payments[id]
	switch {
	case !ok:
		return PaymentStatus{}, nil, fmt.Errorf("payment %s is unknown", id)
	case payment.Status == statusCaptured:
		return PaymentStatus{PaymentID: id, Status: statusCaptured}, nil, nil
	case payment.Status != statusAuthorized:
		return PaymentStatus{}, nil, fmt.Errorf("payment %s is %s, not AUTHORIZED", id, payment.Status)
	case strings.HasPrefix(payment.Customer, nocapturePrefix):
		return PaymentStatus{}, nil, fmt.Errorf("the capture of payment %s is refused (customer %s)", id,
			payment.Customer)
	}
	payment.Status = statusCaptured
	event := &PaymentCaptured{PaymentID: id, OrderID: payment.OrderID, Amount: payment.Amount, At: now()}
	p.addFactLocked(payment, event.MessageType(), event.At)
	p.emitLocked(*payment)
	return PaymentStatus{PaymentID: id, Status: statusCaptured}, event, nil
}

// refund makes a PENDING, AUTHORIZED or CAPTURED payment REFUNDED and returns the event to publish; a REFUNDED or
// DECLINED payment is unchanged (no event), and an unknown one is UNKNOWN, nothing recorded. It never fails.
func (p *Payments) refund(id string) (PaymentStatus, *PaymentRefunded) {
	p.mu.Lock()
	defer p.mu.Unlock()
	payment, ok := p.payments[id]
	if !ok {
		return PaymentStatus{PaymentID: id, Status: statusUnknown}, nil
	}
	switch payment.Status {
	case statusPending, statusAuthorized, statusCaptured:
	default:
		return PaymentStatus{PaymentID: id, Status: payment.Status}, nil
	}
	payment.Status = statusRefunded
	event := &PaymentRefunded{PaymentID: id, OrderID: payment.OrderID, Amount: payment.Amount, At: now()}
	p.addFactLocked(payment, event.MessageType(), event.At)
	p.emitLocked(*payment)
	return PaymentStatus{PaymentID: id, Status: statusRefunded}, event
}

// statusAfter is the status a payment has after the event typ.
var statusAfter = map[string]string{
	PaymentAuthorized{}.MessageType(): statusAuthorized,
	PaymentDeclined{}.MessageType():   statusDeclined,
	PaymentCaptured{}.MessageType():   statusCaptured,
	PaymentRefunded{}.MessageType():   statusRefunded,
}

// undo takes back the change of the payment id that the event typ (at at) was to publish, when it could not be
// published: the fact always goes (the event was never published), and, while the status is still the one the event
// gave, the status is again the one its last remaining fact gave it (PENDING with none).
func (p *Payments) undo(id, typ, at string) {
	p.mu.Lock()
	defer p.mu.Unlock()
	payment, ok := p.payments[id]
	if !ok {
		return
	}
	p.removeFactLocked(payment, typ, at)
	if payment.Status != statusAfter[typ] {
		return
	}
	payment.Status = statusPending
	for _, f := range p.history[payment.OrderID] {
		if f.paymentID == id {
			payment.Status = statusAfter[f.Type]
		}
	}
	p.emitLocked(*payment)
}

// outcomeEvent is the event of a saga's outcome.
var outcomeEvent = map[string]string{
	statusAuthorized: PaymentAuthorized{}.MessageType(),
	statusDeclined:   PaymentDeclined{}.MessageType(),
}

// errOutcomeTaken is settle's answer when the payment already holds another outcome of its saga: another handling of
// the same saga set it and has not committed yet. The handling that meets it fails. The library attempts an event's
// handling twice in quick succession (a deadline's is left for its next claim), and by then finds the saga as the
// winner left it (ended); an event's handling that loses both attempts is parked as a saga failure, and nothing is
// published for it.
var errOutcomeTaken = errors.New("the payment already holds another outcome of its saga")

// settle sets the payment saga's outcome, AUTHORIZED or DECLINED with its reason, before the saga records the event
// (contracts/messages.md, "The story's sagas"), and returns the event's `at`:
//
//   - the same outcome set again (the saga's handler run again after its transaction rolled back): ok, with the `at`
//     it was set with;
//   - a PENDING payment: the outcome is set, ok;
//   - an unknown payment (lost on restart) or a REFUNDED one (never overwritten): ok is false, nothing changes, and the
//     event must not be published;
//   - any other status (another outcome of the saga, set by a handling that has not committed yet): errOutcomeTaken,
//     nothing changes.
func (p *Payments) settle(id, status, reason string) (at string, ok bool, err error) {
	typ, isOutcome := outcomeEvent[status]
	if !isOutcome {
		return "", false, nil
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	payment, known := p.payments[id]
	if !known {
		return "", false, nil
	}
	if payment.Status == status && payment.Reason == reason {
		for _, f := range slices.Backward(p.history[payment.OrderID]) {
			if f.paymentID == id && f.Type == typ {
				return f.At, true, nil
			}
		}
	}
	switch payment.Status {
	case statusPending:
	case statusRefunded:
		return "", false, nil
	default:
		return "", false, fmt.Errorf("payment %s is %s %s, not %s %s: %w", id, payment.Status, payment.Reason, status,
			reason, errOutcomeTaken)
	}
	payment.Status, payment.Reason = status, reason
	at = now()
	p.addFactLocked(payment, typ, at)
	p.emitLocked(*payment)
	return at, true, nil
}

// get is the payment id, written with status UNKNOWN when this instance does not know it.
func (p *Payments) get(id string) Payment {
	p.mu.Lock()
	defer p.mu.Unlock()
	if payment, ok := p.payments[id]; ok {
		return *payment
	}
	return Payment{PaymentID: id, Status: statusUnknown}
}

// list is the payments whose id starts with prefix, in the order they were recorded.
func (p *Payments) list(prefix string) []Payment {
	p.mu.Lock()
	defer p.mu.Unlock()
	listed := []Payment{}
	for _, id := range p.ids {
		if strings.HasPrefix(id, prefix) {
			listed = append(listed, *p.payments[id])
		}
	}
	return listed
}

// byOrder is the last payment recorded with orderID.
func (p *Payments) byOrder(orderID string) (Payment, bool) {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.byOrderLocked(orderID)
}

func (p *Payments) byOrderLocked(orderID string) (Payment, bool) {
	for _, id := range slices.Backward(p.ids) {
		if payment := p.payments[id]; payment.OrderID == orderID {
			return *payment, true
		}
	}
	return Payment{}, false
}

// facts is what this instance knows of the order orderID: the status of its last payment (UNKNOWN when none) and the
// story events published for it, oldest first.
func (p *Payments) facts(orderID string) (string, []Fact) {
	p.mu.Lock()
	defer p.mu.Unlock()
	status := statusUnknown
	if payment, ok := p.byOrderLocked(orderID); ok {
		status = payment.Status
	}
	facts := []Fact{}
	for _, f := range p.history[orderID] {
		facts = append(facts, f.Fact)
	}
	return status, facts
}

// flagOrder sets a flag of every payment recorded with orderID; a flag emits nothing.
func (p *Payments) flagOrder(orderID string, set func(*Payment)) {
	p.mu.Lock()
	defer p.mu.Unlock()
	for _, payment := range p.payments {
		if payment.OrderID == orderID {
			set(payment)
		}
	}
}

// orderCancelled reacts to orders.OrderCancelled: the order's payments are orderCancelled.
func (p *Payments) orderCancelled(orderID string) {
	p.flagOrder(orderID, func(payment *Payment) { payment.OrderCancelled = true })
}

// settled reacts to shipping.ShipmentDelivered: the order's payments are settled.
func (p *Payments) settled(orderID string) {
	p.flagOrder(orderID, func(payment *Payment) { payment.Settled = true })
}

// registerPayments registers the payments' handlers on app: the three commands, the point query, the streaming query
// and the subscription query.
func registerPayments(app *snodra.App, p *Payments) error {
	err := errors.Join(
		snodra.CommandHandler(app, func(ctx context.Context, cmd AuthorizePayment) (PaymentStatus, error) {
			return p.handleAuthorize(ctx, app, cmd)
		}),
		snodra.CommandHandler(app, func(ctx context.Context, cmd CapturePayment) (PaymentStatus, error) {
			reply, event, err := p.capture(cmd.PaymentID)
			if err != nil || event == nil {
				return reply, err
			}
			if err := snodra.Publish(ctx, app.Events(), *event, snodra.Key(event.OrderID)); err != nil {
				p.undo(cmd.PaymentID, event.MessageType(), event.At)
				return PaymentStatus{}, snodra.Retryable(err)
			}
			return reply, nil
		}),
		snodra.CommandHandler(app, func(ctx context.Context, cmd RefundPayment) (PaymentStatus, error) {
			reply, event := p.refund(cmd.PaymentID)
			if event == nil {
				return reply, nil
			}
			if err := snodra.Publish(ctx, app.Events(), *event, snodra.Key(event.OrderID)); err != nil {
				p.undo(cmd.PaymentID, event.MessageType(), event.At)
				return PaymentStatus{}, snodra.Retryable(err)
			}
			return reply, nil
		}),
		snodra.QueryHandler(app, func(_ context.Context, q GetPayment) (Payment, error) {
			return p.get(q.PaymentID), nil
		}),
		snodra.StreamingQueryHandler(app, func(ctx context.Context, q ListPayments, w *snodra.StreamWriter[Payment]) error {
			for _, payment := range p.list(q.Prefix) {
				if err := w.Send(ctx, payment); err != nil {
					return err
				}
			}
			return nil
		}),
	)
	if err != nil {
		return err
	}
	updates, err := snodra.SubscriptionQueryHandler[WatchPayment, Payment, Payment](app,
		func(_ context.Context, q WatchPayment) (Payment, error) { return p.get(q.PaymentID), nil })
	if err != nil {
		return err
	}
	p.mu.Lock()
	p.updates = updates
	p.mu.Unlock()
	return nil
}

// handleAuthorize handles payments.AuthorizePayment: records the payment and publishes payments.PaymentRequested,
// keyed by the order, which starts the payment saga.
func (p *Payments) handleAuthorize(ctx context.Context, app *snodra.App, cmd AuthorizePayment) (PaymentStatus, error) {
	if strings.TrimSpace(cmd.PaymentID) == "" || strings.TrimSpace(cmd.OrderID) == "" ||
		strings.TrimSpace(cmd.Customer) == "" || cmd.Amount < 1 {
		return PaymentStatus{}, snodra.InvalidRequest("paymentId, orderId and customer must not be blank, amount at least 1")
	}
	reply, recorded := p.authorize(cmd)
	if !recorded {
		return reply, nil
	}
	requested := PaymentRequested{PaymentID: cmd.PaymentID, OrderID: cmd.OrderID, Customer: cmd.Customer,
		Amount: cmd.Amount, At: now()}
	if err := snodra.Publish(ctx, app.Events(), requested, snodra.Key(cmd.OrderID)); err != nil {
		p.forget(cmd.PaymentID)
		return PaymentStatus{}, snodra.Retryable(err)
	}
	return reply, nil
}

// ---- HTTP (contracts/http.md, "The story") -------------------------------------------------------------------------

func (s *server) storyRoutes(mux *http.ServeMux) {
	mux.Handle("POST /payments", endpoint(s.postPayment))
	mux.Handle("POST /payments/{paymentId}/capture", endpoint(s.capturePayment))
	mux.Handle("POST /payments/{paymentId}/refund", endpoint(s.refundPayment))
	mux.Handle("GET /payments/{paymentId}", endpoint(s.getPayment))
	mux.Handle("GET /payments", endpoint(s.listPayments))
	mux.Handle("GET /payments/{paymentId}/watch", endpoint(s.watchPayment))
	mux.Handle("GET /scatter/order-facts", endpoint(s.scatterOrderFacts))
}

// paymentRequest is the payments.AuthorizePayment of a POST /payments body {orderId, customer, amount, paymentId?}:
// every field of its JSON type, the strings not blank, amount at least 1, paymentId pay-<orderId> when left out.
func paymentRequest(body []byte) (AuthorizePayment, error) {
	fields, err := readFields(body)
	if err != nil {
		return AuthorizePayment{}, err
	}
	orderID, err := fields.text("orderId")
	if err != nil {
		return AuthorizePayment{}, err
	}
	customer, err := fields.text("customer")
	if err != nil {
		return AuthorizePayment{}, err
	}
	amount, err := fields.integer("amount", 1)
	if err != nil {
		return AuthorizePayment{}, err
	}
	paymentID := paymentIDPrefix + orderID
	if fields.has("paymentId") {
		if paymentID, err = fields.text("paymentId"); err != nil {
			return AuthorizePayment{}, err
		}
	}
	return AuthorizePayment{PaymentID: paymentID, OrderID: orderID, Customer: customer, Amount: amount}, nil
}

// postPayment is POST /payments: 202 with the reply.
func (s *server) postPayment(r *http.Request) (int, any, error) {
	body, err := readBody(r)
	if err != nil {
		return 0, nil, err
	}
	cmd, err := paymentRequest(body)
	if err != nil {
		return 0, nil, err
	}
	reply, err := s.callAuthorize(r.Context(), cmd)
	if err != nil {
		return 0, nil, err
	}
	return http.StatusAccepted, reply, nil
}

// callAuthorize sends payments.AuthorizePayment with the order as routing key: POST /payments, and the built-in
// schedule.
func (s *server) callAuthorize(ctx context.Context, cmd AuthorizePayment) (PaymentStatus, error) {
	return snodra.Send[PaymentStatus](ctx, s.app.Commands(), cmd, snodra.RoutingKey(cmd.OrderID))
}

// callGetPayment sends payments.GetPayment: GET /payments/{paymentId}, the capture and the refund, and the built-in
// schedule.
func (s *server) callGetPayment(ctx context.Context, id string) (Payment, error) {
	return snodra.Send[Payment](ctx, s.app.Queries(), GetPayment{PaymentID: id})
}

// pathID is the path's id name, a 400 when it is blank.
func pathID(r *http.Request, name string) (string, error) {
	id := r.PathValue(name)
	if strings.TrimSpace(id) == "" {
		return "", badRequest("%s must not be blank", name)
	}
	return id, nil
}

// knownPayment is the payment of the path, a 404 when this instance does not know it.
func (s *server) knownPayment(r *http.Request) (Payment, error) {
	id, err := pathID(r, "paymentId")
	if err != nil {
		return Payment{}, err
	}
	payment, err := s.callGetPayment(r.Context(), id)
	if err != nil {
		return Payment{}, err
	}
	if payment.Status == statusUnknown {
		return Payment{}, notFound("no payment %s", id)
	}
	return payment, nil
}

func (s *server) getPayment(r *http.Request) (int, any, error) {
	return answer(s.knownPayment(r))
}

// capturePayment is POST /payments/{paymentId}/capture: GetPayment first (404 when unknown), then CapturePayment
// with the payment's order as routing key; a refused capture is the handler's error, 502 HANDLER_ERROR.
func (s *server) capturePayment(r *http.Request) (int, any, error) {
	payment, err := s.knownPayment(r)
	if err != nil {
		return 0, nil, err
	}
	return answer(snodra.Send[PaymentStatus](r.Context(), s.app.Commands(), CapturePayment{PaymentID: payment.PaymentID},
		snodra.RoutingKey(payment.OrderID)))
}

// refundPayment is POST /payments/{paymentId}/refund, as the capture.
func (s *server) refundPayment(r *http.Request) (int, any, error) {
	payment, err := s.knownPayment(r)
	if err != nil {
		return 0, nil, err
	}
	return answer(snodra.Send[PaymentStatus](r.Context(), s.app.Commands(), RefundPayment{PaymentID: payment.PaymentID},
		snodra.RoutingKey(payment.OrderID)))
}

// List is the answer of a story list (GET /payments): the items in arrival order and their number.
type List[T any] struct {
	Items []T `json:"items"`
	Count int `json:"count"`
}

// listPayments is GET /payments?prefix=&take=0&credit=64: streams payments.ListPayments and collects it.
func (s *server) listPayments(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	take, err := p.integer("take", 0, 0)
	if err != nil {
		return 0, nil, err
	}
	credit, err := p.integer("credit", 64, 1)
	if err != nil {
		return 0, nil, err
	}
	return answer(collectList[Payment](r.Context(), s.app, ListPayments{Prefix: p.get("prefix")}, take, credit))
}

// collectList streams q from one instance and collects the items; take above 0 stops after that many and cancels the
// stream (a normal end).
func collectList[T any](ctx context.Context, app *snodra.App, q snodra.Message, take, credit int64) (List[T], error) {
	items := []T{}
	options := []snodra.SendOption{snodra.Timeout(streamIdleTimeout), snodra.InitialCredit(clampUint32(credit))}
	for item, err := range snodra.Stream[T](ctx, app.Queries(), q, options...) {
		if err != nil {
			return List[T]{}, err
		}
		items = append(items, item)
		if take > 0 && int64(len(items)) >= take {
			break
		}
	}
	return List[T]{Items: items, Count: len(items)}, nil
}

// watchPayment is GET /payments/{paymentId}/watch?updates=1&timeoutMs=10000, as GET /subscribe/counter.
func (s *server) watchPayment(r *http.Request) (int, any, error) {
	id, err := pathID(r, "paymentId")
	if err != nil {
		return 0, nil, err
	}
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	wanted, timeout, err := watchParams(p)
	if err != nil {
		return 0, nil, err
	}
	return answer(watch[Payment, Payment](r.Context(), s.app, WatchPayment{PaymentID: id}, wanted, timeout, func() {}))
}
