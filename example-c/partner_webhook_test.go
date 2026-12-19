package main

// The partner's webhook and topic (contracts/partner.md, contracts/http.md): the raw body is verified before it is
// read, a delivery is applied once by its deliveryId, and the topic record becomes the same GatewayAnswered event.

import (
	"bytes"
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	snodra "github.com/snodra/snodra-messaging-go"
)

// webhookApp is a started app with the webhook route and a handler counting the GatewayAnswered events it applies;
// the count and the delivery ids the handler saw.
func webhookApp(t *testing.T, secret string) (*server, *atomic.Int64, *[]string) {
	t.Helper()
	app, err := snodra.New(
		snodra.ServiceName("example-c"),
		snodra.HubAddress("127.0.0.1:1"),
		snodra.WithStore(snodra.NewMemoryMessageStore()),
		snodra.WithEventStore(snodra.NewMemoryEventStore()),
	)
	if err != nil {
		t.Fatal(err)
	}
	var handled atomic.Int64
	var deliveries []string
	if err := snodra.EventHandler(app, func(ctx context.Context, e GatewayAnswered) error {
		handled.Add(1)
		deliveries = append(deliveries, e.PaymentID+"/"+e.Customer)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if err := app.Start(context.Background()); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = app.Shutdown(ctx)
	})
	return &server{settings: Settings{Service: "example-c", PartnerWebhookSecret: secret}, app: app}, &handled, &deliveries
}

// postWebhook posts body to the webhook route with signature as X-Snodra-Signature ("" for none).
func postWebhook(t *testing.T, s *server, body []byte, signature string) int {
	t.Helper()
	mux := http.NewServeMux()
	s.partnerRoutes(mux)
	request := httptest.NewRequest(http.MethodPost, "/partner/webhook", bytes.NewReader(body))
	request.Header.Set("Content-Type", "application/json")
	if signature != "" {
		request.Header.Set(snodra.WebhookSignatureHeader, signature)
	}
	recorder := httptest.NewRecorder()
	mux.ServeHTTP(recorder, request)
	return recorder.Code
}

func signed(secret string, body []byte) string {
	hex, err := snodra.WebhookHMACHex(secret, body)
	if err != nil {
		panic(err)
	}
	return "sha256=" + hex
}

const webhookBody = `{"deliveryId":"printed-pay-ord-1-k:0","jobId":"pay-ord-1","name":"webhook-ada"}`

func TestAWebhookWithTheSharedSecretAppliesTheDeliveryOnce(t *testing.T) {
	s, handled, deliveries := webhookApp(t, testWebhookSecret)
	for attempt := 1; attempt <= 2; attempt++ {
		if status := postWebhook(t, s, []byte(webhookBody), signed(testWebhookSecret, []byte(webhookBody))); status != http.StatusOK {
			t.Fatalf("attempt %d: %d, want 200", attempt, status)
		}
	}
	if got := handled.Load(); got != 1 {
		t.Errorf("%d GatewayAnswered handled, want 1", got)
	}
	if want := []string{"pay-ord-1/webhook-ada"}; len(*deliveries) != 1 || (*deliveries)[0] != want[0] {
		t.Errorf("deliveries %v, want %v", *deliveries, want)
	}
}

// paddedWebhookBody is the valid notification followed by JSON whitespace, up to size bytes; size must be at least
// len(webhookBody).
func paddedWebhookBody(size int) []byte {
	body := append([]byte(webhookBody), bytes.Repeat([]byte(" "), size-len(webhookBody))...)
	if len(body) != size {
		panic("the padded body is the wrong size")
	}
	return body
}

func TestAWebhookBodyAtTheLimitIsAccepted(t *testing.T) {
	s, handled, _ := webhookApp(t, testWebhookSecret)
	body := paddedWebhookBody(maxPartnerWebhookBody)
	if status := postWebhook(t, s, body, signed(testWebhookSecret, body)); status != http.StatusOK {
		t.Fatalf("%d, want 200", status)
	}
	if handled.Load() != 1 {
		t.Errorf("%d handled, want 1", handled.Load())
	}
}

func TestAWebhookBodyOverTheLimitIsRefusedBeforeVerification(t *testing.T) {
	s, handled, _ := webhookApp(t, testWebhookSecret)
	body := paddedWebhookBody(maxPartnerWebhookBody + 1)
	// The full body is signed correctly: the refusal is the size, before the signature is checked. Truncating it to
	// the limit would leave a whole, valid notification, so a handler count of zero also proves nothing was dispatched.
	for name, signature := range map[string]string{
		"valid signature":   signed(testWebhookSecret, body),
		"another signature": signed("another-secret", body),
	} {
		if status := postWebhook(t, s, body, signature); status != http.StatusRequestEntityTooLarge {
			t.Errorf("%s: %d, want 413", name, status)
		}
	}
	if handled.Load() != 0 {
		t.Errorf("%d handled, want none", handled.Load())
	}
}

func TestAWebhookWithTheSecretHeaderIsAccepted(t *testing.T) {
	s, handled, _ := webhookApp(t, testWebhookSecret)
	mux := http.NewServeMux()
	s.partnerRoutes(mux)
	request := httptest.NewRequest(http.MethodPost, "/partner/webhook", strings.NewReader(webhookBody))
	request.Header.Set(snodra.WebhookSecretHeader, testWebhookSecret)
	recorder := httptest.NewRecorder()
	mux.ServeHTTP(recorder, request)
	if recorder.Code != http.StatusOK || handled.Load() != 1 {
		t.Errorf("%d, %d handled", recorder.Code, handled.Load())
	}
}

func TestAWebhookWithAWrongSignatureIsRefused(t *testing.T) {
	s, handled, _ := webhookApp(t, testWebhookSecret)
	for name, signature := range map[string]string{
		"another secret": signed("another-secret", []byte(webhookBody)),
		"another body":   signed(testWebhookSecret, []byte("tampered")),
		"none":           "",
	} {
		if status := postWebhook(t, s, []byte(webhookBody), signature); status != http.StatusUnauthorized {
			t.Errorf("%s: %d, want 401", name, status)
		}
	}
	if handled.Load() != 0 {
		t.Errorf("%d handled, want none", handled.Load())
	}
}

func TestAWebhookThatIsNoNotificationIsRefused(t *testing.T) {
	s, handled, _ := webhookApp(t, testWebhookSecret)
	for _, body := range []string{`not json`, `{}`, `{"deliveryId":"d","jobId":"pay-1"}`} {
		if status := postWebhook(t, s, []byte(body), signed(testWebhookSecret, []byte(body))); status != http.StatusBadRequest {
			t.Errorf("%q: %d, want 400", body, status)
		}
	}
	if handled.Load() != 0 {
		t.Errorf("%d handled, want none", handled.Load())
	}
}

func TestThePartnerTranslatorUsesTheDeliveryIdAsItsDedupeKey(t *testing.T) {
	translated, err := translatePartner(snodra.ExternalRecord{Payload: []byte(webhookBody)})
	if err != nil {
		t.Fatal(err)
	}
	event, ok := translated.Event.(GatewayAnswered)
	if !ok || event.PaymentID != "pay-ord-1" || event.Customer != "webhook-ada" {
		t.Errorf("event %+v", translated.Event)
	}
	if translated.DedupeKey != "printed-pay-ord-1-k:0" {
		t.Errorf("dedupe key %q", translated.DedupeKey)
	}
	if _, err := translatePartner(snodra.ExternalRecord{Payload: []byte(`{}`)}); err == nil {
		t.Error("a record that is no notification was translated")
	}
}
