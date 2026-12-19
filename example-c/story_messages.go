package main

// The order story's message types as example-c sees them (contracts/messages.md, "The story"): the payments it owns,
// the payment saga's private types, the nineteen story events every service consumes and the shared query
// examples.OrderFacts. Every one is version 1.
//
// The nineteen events and examples.OrderFacts are declared by all five services, so they declare the checked-in
// schemas of contracts/schemas/ as their overrides, byte for byte (schemas.go). The payments' commands and queries and
// the saga's private types are example-c's alone: the library generates their documents.

import snodra "github.com/snodra/snodra-messaging-go"

// The statuses of a payment (contracts/messages.md, "The story: values"); UNKNOWN is a payment this instance does not
// know.
const (
	statusUnknown    = "UNKNOWN"
	statusPending    = "PENDING"
	statusAuthorized = "AUTHORIZED"
	statusDeclined   = "DECLINED"
	statusCaptured   = "CAPTURED"
	statusRefunded   = "REFUNDED"
)

// ---- Payments (example-c) ------------------------------------------------------------------------------------------

// Payment is a payment as example-c keeps it: reason is that of its payments.PaymentDeclined, the flags are set by the
// plain event handlers.
type Payment struct {
	PaymentID      string `json:"paymentId"`
	OrderID        string `json:"orderId"`
	Customer       string `json:"customer"`
	Amount         int64  `json:"amount"`
	Status         string `json:"status"`
	Reason         string `json:"reason"`
	OrderCancelled bool   `json:"orderCancelled"`
	Settled        bool   `json:"settled"`
}

// PaymentStatus is the reply of the payments' three commands.
type PaymentStatus struct {
	PaymentID string `json:"paymentId"`
	Status    string `json:"status"`
}

// AuthorizePayment records a payment PENDING and starts the payment saga.
type AuthorizePayment struct {
	PaymentID string `json:"paymentId"`
	OrderID   string `json:"orderId"`
	Customer  string `json:"customer"`
	Amount    int64  `json:"amount"`
}

func (AuthorizePayment) MessageType() string { return "payments.AuthorizePayment" }

// CapturePayment captures an AUTHORIZED payment.
type CapturePayment struct {
	PaymentID string `json:"paymentId"`
}

func (CapturePayment) MessageType() string { return "payments.CapturePayment" }

// RefundPayment refunds a payment that is PENDING, AUTHORIZED or CAPTURED.
type RefundPayment struct {
	PaymentID string `json:"paymentId"`
}

func (RefundPayment) MessageType() string { return "payments.RefundPayment" }

// GetPayment is the point query of one payment.
type GetPayment struct {
	PaymentID string `json:"paymentId"`
}

func (GetPayment) MessageType() string { return "payments.GetPayment" }

// ListPayments streams the payments whose paymentId starts with prefix.
type ListPayments struct {
	Prefix string `json:"prefix"`
}

func (ListPayments) MessageType() string { return "payments.ListPayments" }

// WatchPayment is the subscription query of one payment: its Payment, then a Payment at each change of its status.
type WatchPayment struct {
	PaymentID string `json:"paymentId"`
}

func (WatchPayment) MessageType() string { return "payments.WatchPayment" }

// ---- The payments' events, published by example-c and consumed by all four (shared schemas) ---------------------

// PaymentAuthorized is published by the payment saga when the gateway authorized the payment, keyed by orderId.
type PaymentAuthorized struct {
	PaymentID string `json:"paymentId"`
	OrderID   string `json:"orderId"`
	Amount    int64  `json:"amount"`
	At        string `json:"at"`
}

func (PaymentAuthorized) MessageType() string { return "payments.PaymentAuthorized" }
func (PaymentAuthorized) JSONSchema() []byte  { return schema("payments.PaymentAuthorized.json") }

// PaymentDeclined is published by the payment saga when the payment is not authorized, keyed by orderId.
type PaymentDeclined struct {
	PaymentID string `json:"paymentId"`
	OrderID   string `json:"orderId"`
	Reason    string `json:"reason"`
	At        string `json:"at"`
}

func (PaymentDeclined) MessageType() string { return "payments.PaymentDeclined" }
func (PaymentDeclined) JSONSchema() []byte  { return schema("payments.PaymentDeclined.json") }

// PaymentCaptured is published while handling payments.CapturePayment, keyed by orderId.
type PaymentCaptured struct {
	PaymentID string `json:"paymentId"`
	OrderID   string `json:"orderId"`
	Amount    int64  `json:"amount"`
	At        string `json:"at"`
}

func (PaymentCaptured) MessageType() string { return "payments.PaymentCaptured" }
func (PaymentCaptured) JSONSchema() []byte  { return schema("payments.PaymentCaptured.json") }

// PaymentRefunded is published while handling payments.RefundPayment, keyed by orderId.
type PaymentRefunded struct {
	PaymentID string `json:"paymentId"`
	OrderID   string `json:"orderId"`
	Amount    int64  `json:"amount"`
	At        string `json:"at"`
}

func (PaymentRefunded) MessageType() string { return "payments.PaymentRefunded" }
func (PaymentRefunded) JSONSchema() []byte  { return schema("payments.PaymentRefunded.json") }

// ---- The payment saga's private types (example-c's alone) ----------------------------------------------------------

// PaymentRequested is published while handling payments.AuthorizePayment, keyed by orderId; it starts the saga.
type PaymentRequested struct {
	PaymentID string `json:"paymentId"`
	OrderID   string `json:"orderId"`
	Customer  string `json:"customer"`
	Amount    int64  `json:"amount"`
	At        string `json:"at"`
}

func (PaymentRequested) MessageType() string { return "payments.PaymentRequested" }

// SubmitToGateway submits the partner job {jobId, name: customer, the service's reply targets}. No reply content.
type SubmitToGateway struct {
	JobID    string `json:"jobId"`
	Customer string `json:"customer"`
}

func (SubmitToGateway) MessageType() string { return "payments.SubmitToGateway" }

// PollGateway asks the partner about the job jobId, poll number attempt (from 1). No reply content.
type PollGateway struct {
	JobID   string `json:"jobId"`
	Attempt int64  `json:"attempt"`
}

func (PollGateway) MessageType() string { return "payments.PollGateway" }

// GatewayAnswered is published by the poll handler, keyed by paymentId, when the gateway's job is done.
type GatewayAnswered struct {
	PaymentID string `json:"paymentId"`
	Customer  string `json:"customer"`
}

func (GatewayAnswered) MessageType() string { return "payments.GatewayAnswered" }

// ---- The other services' story events, which every service consumes (shared schemas) ----------------------------

// OrderPlaced is published by example-a while handling orders.PlaceOrder.
type OrderPlaced struct {
	OrderID  string `json:"orderId"`
	Customer string `json:"customer"`
	SKU      string `json:"sku"`
	Quantity int64  `json:"quantity"`
	Amount   int64  `json:"amount"`
	At       string `json:"at"`
}

func (OrderPlaced) MessageType() string { return "orders.OrderPlaced" }
func (OrderPlaced) JSONSchema() []byte  { return schema("orders.OrderPlaced.json") }

// OrderConfirmed is published by example-a while handling orders.ConfirmOrder.
type OrderConfirmed struct {
	OrderID string `json:"orderId"`
	At      string `json:"at"`
}

func (OrderConfirmed) MessageType() string { return "orders.OrderConfirmed" }
func (OrderConfirmed) JSONSchema() []byte  { return schema("orders.OrderConfirmed.json") }

// OrderCancelled is published by example-a while handling orders.CancelOrder.
type OrderCancelled struct {
	OrderID string `json:"orderId"`
	Reason  string `json:"reason"`
	Detail  string `json:"detail"`
	At      string `json:"at"`
}

func (OrderCancelled) MessageType() string { return "orders.OrderCancelled" }
func (OrderCancelled) JSONSchema() []byte  { return schema("orders.OrderCancelled.json") }

// OrderCompleted is published by example-a while handling orders.CompleteOrder.
type OrderCompleted struct {
	OrderID string `json:"orderId"`
	At      string `json:"at"`
}

func (OrderCompleted) MessageType() string { return "orders.OrderCompleted" }
func (OrderCompleted) JSONSchema() []byte  { return schema("orders.OrderCompleted.json") }

// StockReserved is published by example-b while handling stock.ReserveStock.
type StockReserved struct {
	OrderID  string `json:"orderId"`
	SKU      string `json:"sku"`
	Quantity int64  `json:"quantity"`
	Level    int64  `json:"level"`
	At       string `json:"at"`
}

func (StockReserved) MessageType() string { return "stock.StockReserved" }
func (StockReserved) JSONSchema() []byte  { return schema("stock.StockReserved.json") }

// StockReleased is published by example-b when a reservation is released.
type StockReleased struct {
	OrderID  string `json:"orderId"`
	SKU      string `json:"sku"`
	Quantity int64  `json:"quantity"`
	Level    int64  `json:"level"`
	At       string `json:"at"`
}

func (StockReleased) MessageType() string { return "stock.StockReleased" }
func (StockReleased) JSONSchema() []byte  { return schema("stock.StockReleased.json") }

// StockRestocked is published by example-b while handling stock.Restock.
type StockRestocked struct {
	SKU      string `json:"sku"`
	Quantity int64  `json:"quantity"`
	Level    int64  `json:"level"`
	At       string `json:"at"`
}

func (StockRestocked) MessageType() string { return "stock.StockRestocked" }
func (StockRestocked) JSONSchema() []byte  { return schema("stock.StockRestocked.json") }

// StockLow is published by example-b when a reservation leaves an SKU low.
type StockLow struct {
	SKU       string `json:"sku"`
	Level     int64  `json:"level"`
	RestockID string `json:"restockId"`
	At        string `json:"at"`
}

func (StockLow) MessageType() string { return "stock.StockLow" }
func (StockLow) JSONSchema() []byte  { return schema("stock.StockLow.json") }

// ShipmentCreated is published by example-d while handling shipping.CreateShipment.
type ShipmentCreated struct {
	ShipmentID string `json:"shipmentId"`
	OrderID    string `json:"orderId"`
	Customer   string `json:"customer"`
	At         string `json:"at"`
}

func (ShipmentCreated) MessageType() string { return "shipping.ShipmentCreated" }
func (ShipmentCreated) JSONSchema() []byte  { return schema("shipping.ShipmentCreated.json") }

// ShipmentDispatched is published by example-d's shipment saga when the carrier's label is ready.
type ShipmentDispatched struct {
	ShipmentID string `json:"shipmentId"`
	OrderID    string `json:"orderId"`
	At         string `json:"at"`
}

func (ShipmentDispatched) MessageType() string { return "shipping.ShipmentDispatched" }
func (ShipmentDispatched) JSONSchema() []byte  { return schema("shipping.ShipmentDispatched.json") }

// ShipmentDelivered is published by example-d while handling shipping.MarkDelivered.
type ShipmentDelivered struct {
	ShipmentID string `json:"shipmentId"`
	OrderID    string `json:"orderId"`
	At         string `json:"at"`
}

func (ShipmentDelivered) MessageType() string { return "shipping.ShipmentDelivered" }
func (ShipmentDelivered) JSONSchema() []byte  { return schema("shipping.ShipmentDelivered.json") }

// ShipmentCancelled is published by example-d when a shipment is cancelled.
type ShipmentCancelled struct {
	ShipmentID string `json:"shipmentId"`
	OrderID    string `json:"orderId"`
	Reason     string `json:"reason"`
	At         string `json:"at"`
}

func (ShipmentCancelled) MessageType() string { return "shipping.ShipmentCancelled" }
func (ShipmentCancelled) JSONSchema() []byte {
	return schema("shipping.ShipmentCancelled.json")
}

// InvoiceIssued is published by example-e's invoicing saga when the invoice of orderId is issued.
type InvoiceIssued struct {
	InvoiceID string `json:"invoiceId"`
	OrderID   string `json:"orderId"`
	Customer  string `json:"customer"`
	SKU       string `json:"sku"`
	Amount    int64  `json:"amount"`
	Number    string `json:"number"`
	At        string `json:"at"`
}

func (InvoiceIssued) MessageType() string { return "billing.InvoiceIssued" }
func (InvoiceIssued) JSONSchema() []byte  { return schema("billing.InvoiceIssued.json") }

// InvoiceVoided is published by example-e while handling billing.VoidInvoice, keyed by orderId.
type InvoiceVoided struct {
	InvoiceID string `json:"invoiceId"`
	OrderID   string `json:"orderId"`
	Reason    string `json:"reason"`
	At        string `json:"at"`
}

func (InvoiceVoided) MessageType() string { return "billing.InvoiceVoided" }
func (InvoiceVoided) JSONSchema() []byte  { return schema("billing.InvoiceVoided.json") }

// CreditNoteIssued is published by example-e while handling billing.CreditInvoice, keyed by orderId.
type CreditNoteIssued struct {
	CreditNoteID string `json:"creditNoteId"`
	InvoiceID    string `json:"invoiceId"`
	OrderID      string `json:"orderId"`
	Amount       int64  `json:"amount"`
	Reason       string `json:"reason"`
	At           string `json:"at"`
}

func (CreditNoteIssued) MessageType() string { return "billing.CreditNoteIssued" }
func (CreditNoteIssued) JSONSchema() []byte {
	return schema("billing.CreditNoteIssued.json")
}

// storyEvents is one value of each of the nineteen story events, in the order of the Types table.
func storyEvents() []snodra.Message {
	return []snodra.Message{
		OrderPlaced{}, OrderConfirmed{}, OrderCancelled{}, OrderCompleted{},
		StockReserved{}, StockReleased{}, StockRestocked{}, StockLow{},
		PaymentAuthorized{}, PaymentDeclined{}, PaymentCaptured{}, PaymentRefunded{},
		ShipmentCreated{}, ShipmentDispatched{}, ShipmentDelivered{}, ShipmentCancelled{},
		InvoiceIssued{}, InvoiceVoided{}, CreditNoteIssued{},
	}
}

// ---- The order facts, a shared query all five serve (shared schemas) ---------------------------------------------

// OrderFacts asks every instance what it knows of the order orderId.
type OrderFacts struct {
	OrderID string `json:"orderId"`
}

func (OrderFacts) MessageType() string        { return "examples.OrderFacts" }
func (OrderFacts) JSONSchema() []byte         { return schema("examples.OrderFacts.json") }
func (OrderFacts) ResponseJSONSchema() []byte { return schema("examples.OrderFacts.response.json") }

// Fact is one story event this instance published for an order: its wire name and its `at`.
type Fact struct {
	Type string `json:"type"`
	At   string `json:"at"`
}

// OrderFactsAnswer answers OrderFacts: status is the status of the order's payment on this instance (UNKNOWN when it
// knows none), facts the events it published for the order, oldest first.
type OrderFactsAnswer struct {
	Service  string `json:"service"`
	Instance string `json:"instance"`
	OrderID  string `json:"orderId"`
	Status   string `json:"status"`
	Facts    []Fact `json:"facts"`
}
