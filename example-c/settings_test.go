package main

import (
	"reflect"
	"testing"
)

func settingsOf(vars map[string]string) (Settings, error) {
	return settingsFrom(func(name string) string { return vars[name] })
}

func TestTheDefaultsSuitARunOnTheHost(t *testing.T) {
	s, err := settingsOf(nil)
	if err != nil {
		t.Fatal(err)
	}
	want := Settings{
		Service:              "example-c",
		Instance:             "local",
		Port:                 8093,
		Neighbour:            "example-d",
		DatabaseURL:          "postgres://examples:examples@localhost:5432/example_c",
		HubHTTPURLs:          []string{"http://localhost:7001"},
		HubTokenFile:         "",
		OTLPEndpoint:         "",
		PartnerURL:           "http://localhost:8095",
		PartnerWebhookSecret: "dev-only-partner-webhook-secret",
		PartnerReplyWebhook:  "http://localhost:8093/partner/webhook",
		PartnerTopic:         "partner.example-c.events",
	}
	if !reflect.DeepEqual(s, want) {
		t.Errorf("\n got %+v\nwant %+v", s, want)
	}
}

func TestTheVariablesWinAndABlankOneCountsAsUnset(t *testing.T) {
	s, err := settingsOf(map[string]string{
		"SNODRA_SERVICE_NAME":    "example-c",
		"SERVER_PORT":            "8080",
		"HOSTNAME":               "9d8e7f6a5b4c",
		"EXAMPLES_NEIGHBOUR":     "example-a",
		"SNODRA_STORE_SQL_URL":   " ",
		"HUB_HTTP_URL":           "http://hub:7001/, http://hub-2:7001 ,",
		"HUB_WRITE_TOKEN_FILE":   "/run/secrets/hub-control/dashboard-write.token",
		"SNODRA_OTLP_ENDPOINT":   "http://otel-lgtm:4317",
		"PARTNER_URL":            "http://fake-partner:8080/",
		"PARTNER_WEBHOOK_SECRET": "another-shared-secret",
		"PARTNER_REPLY_WEBHOOK":  "http://example-c:8080/partner/webhook/",
		"PARTNER_TOPIC":          " partner.example-c.other ",
	})
	if err != nil {
		t.Fatal(err)
	}
	if s.Port != 8080 || s.Instance != "9d8e7f6a5b4c" || s.Neighbour != "example-a" {
		t.Errorf("%+v", s)
	}
	if s.DatabaseURL != "postgres://examples:examples@localhost:5432/example_c" {
		t.Errorf("a blank variable is unset: %s", s.DatabaseURL)
	}
	if !reflect.DeepEqual(s.HubHTTPURLs, []string{"http://hub:7001", "http://hub-2:7001"}) {
		t.Errorf("hubs %q", s.HubHTTPURLs)
	}
	if s.HubTokenFile != "/run/secrets/hub-control/dashboard-write.token" || s.OTLPEndpoint != "http://otel-lgtm:4317" {
		t.Errorf("%+v", s)
	}
	if s.PartnerURL != "http://fake-partner:8080" {
		t.Errorf("partner %q, without its trailing slash", s.PartnerURL)
	}
	if s.PartnerWebhookSecret != "another-shared-secret" || s.PartnerReplyWebhook != "http://example-c:8080/partner/webhook" ||
		s.PartnerTopic != "partner.example-c.other" {
		t.Errorf("partner settings %+v", s)
	}
}

func TestANeighbourOutsideTheRingOrAPortThatIsNoneIsRefused(t *testing.T) {
	for _, vars := range []map[string]string{
		{"EXAMPLES_NEIGHBOUR": "example-z"},
		{"SERVER_PORT": "eighty"},
		{"SERVER_PORT": "70000"},
		{"SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB": "on"},
	} {
		if _, err := settingsOf(vars); err == nil {
			t.Errorf("%v accepted", vars)
		}
	}
}

// ThroughHub reads SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB as the library does: off when unset or blank.
func TestThroughHubIsTheLibrarysFlag(t *testing.T) {
	for value, want := range map[string]bool{"": false, "false": false, "0": false, "No": false,
		"true": true, "TRUE": true, "1": true, "yes": true} {
		s, err := settingsOf(map[string]string{"SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB": value})
		if err != nil || s.ThroughHub != want {
			t.Errorf("%q: %v, %v; want %v", value, s.ThroughHub, err, want)
		}
	}
}
