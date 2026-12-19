package main

// The order facts (contracts/messages.md, examples.OrderFacts; contracts/http.md, GET /scatter/order-facts): the
// shared query every service serves, answered from this instance's payments (the status of the order's payment and
// the payment events published for the order), and the scatter-gather that asks every instance of every service.

import (
	"context"
	"net/http"

	snodra "github.com/snodra/snodra-messaging-go"
)

// orderFactsOf is the handler of examples.OrderFacts for this instance.
func orderFactsOf(service, instance string, payments *Payments) func(context.Context, OrderFacts) (OrderFactsAnswer,
	error) {
	return func(_ context.Context, q OrderFacts) (OrderFactsAnswer, error) {
		status, facts := payments.facts(q.OrderID)
		return OrderFactsAnswer{Service: service, Instance: instance, OrderID: q.OrderID, Status: status,
			Facts: facts}, nil
	}
}

// registerFacts registers the shared query's handler on app.
func registerFacts(app *snodra.App, service, instance string, payments *Payments) error {
	return snodra.QueryHandler(app, orderFactsOf(service, instance, payments), snodra.Shared())
}

// OrderFactsGather is GET /scatter/order-facts's answer.
type OrderFactsGather = GatherView[OrderFactsAnswer]

// scatterOrderFacts is GET /scatter/order-facts?orderId=: a missing or blank orderId is a 400.
func (s *server) scatterOrderFacts(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	orderID, err := p.text("orderId", "")
	if err != nil {
		return 0, nil, err
	}
	return answer(s.orderFacts(r.Context(), orderID))
}

// orderFacts asks every live instance of every service what it knows of the order, within the gather's 3 seconds:
// GET /scatter/order-facts, and the built-in schedule.
func (s *server) orderFacts(ctx context.Context, orderID string) (OrderFactsGather, error) {
	return gather[OrderFactsAnswer](ctx, s.app, OrderFacts{OrderID: orderID}, snodra.Timeout(gatherDeadline))
}
