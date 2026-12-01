package main

import (
	"context"
	"errors"
	"net/http/httptest"
	"reflect"
	"testing"
)

func TestOrderFactsAnswerWhatThisInstanceKnows(t *testing.T) {
	payments := newPayments()
	answer := orderFactsOf("example-c", "9d8e7f6a5b4c", payments)

	got, err := answer(context.Background(), OrderFacts{OrderID: "ord-1"})
	want := OrderFactsAnswer{Service: "example-c", Instance: "9d8e7f6a5b4c", OrderID: "ord-1", Status: "UNKNOWN",
		Facts: []Fact{}}
	if err != nil || !reflect.DeepEqual(got, want) {
		t.Fatalf("unknown order: %+v, %v", got, err)
	}

	payments.authorize(AuthorizePayment{PaymentID: "pay-ord-1", OrderID: "ord-1", Customer: "ada", Amount: 20})
	at, _, _ := payments.settle("pay-ord-1", "AUTHORIZED", "")
	got, _ = answer(context.Background(), OrderFacts{OrderID: "ord-1"})
	if got.Status != "AUTHORIZED" || !reflect.DeepEqual(got.Facts, []Fact{{Type: "payments.PaymentAuthorized", At: at}}) {
		t.Errorf("%+v", got)
	}
}

func TestOrderFactsNeedAnOrderID(t *testing.T) {
	s := &server{}
	for _, target := range []string{"/scatter/order-facts", "/scatter/order-facts?orderId=%20"} {
		_, _, err := s.scatterOrderFacts(httptest.NewRequest("GET", target, nil))
		var api *apiError
		if !errors.As(err, &api) || api.Code != "BAD_REQUEST" {
			t.Errorf("%s: %v", target, err)
		}
	}
}
