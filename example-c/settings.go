package main

// The service's own settings, from the environment. The library reads its SNODRA_* variables itself (snodra.FromEnv),
// the Kafka add-on SNODRA_KAFKA_BOOTSTRAP (kafka.FromEnv) and the SQL add-on its SNODRA_STORE_SQL_* (sql.FromEnv).
//
// | Variable | Default | Meaning |
// |---|---|---|
// | SNODRA_SERVICE_NAME | example-c | the service's name (the library reads it too) |
// | SERVER_PORT | 8093 | the HTTP port (8080 in the image) |
// | HOSTNAME | local | this instance's host name, the `instance` it writes |
// | EXAMPLES_NEIGHBOUR | example-d | the next service in the ring, one of the four |
// | SNODRA_STORE_SQL_URL | postgres://examples:examples@localhost:5432/example_c | PostgreSQL, the message store |
// | HUB_HTTP_URL | http://localhost:7001 | the hubs' HTTP API, comma-separated: the dead-letter administration |
// | HUB_WRITE_TOKEN_FILE | none | the file holding the hubs' write token (read at every call) |
// | SNODRA_OTLP_ENDPOINT | none | the OTLP/gRPC endpoint of the metrics; none: no metrics |
// | PARTNER_URL | http://localhost:8095 | where fake-partner, the payment gateway, is (contracts/partner.md) |
// | PARTNER_WEBHOOK_SECRET | dev-only-partner-webhook-secret | the shared webhook secret: a dev-only value shared with fake-partner, not a secret |
// | PARTNER_REPLY_WEBHOOK | http://localhost:<SERVER_PORT>/partner/webhook | this service's webhook as the partner reaches it, sent with every job |
// | PARTNER_TOPIC | partner.example-c.events | this service's reply topic, sent with every job and read as the external source partner |
// | SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB | false | the library's own (snodra.FromEnv): every command and query
// through a hub, its own types' too; read here as well, for GET /info's throughHub |

import (
	"fmt"
	"os"
	"strconv"
	"strings"
)

// Settings is what the service reads from its environment.
type Settings struct {
	Service      string
	Instance     string
	Port         int
	Neighbour    string
	DatabaseURL  string
	HubHTTPURLs  []string
	HubTokenFile string
	OTLPEndpoint string
	PartnerURL   string
	// The partner's answers, as contracts/partner.md says: the shared webhook secret, this service's own webhook
	// and reply topic, sent with every job.
	PartnerWebhookSecret string
	PartnerReplyWebhook  string
	PartnerTopic         string
	// ThroughHub is the library's SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB, read as the library reads it.
	ThroughHub bool
}

// settingsFromEnv reads the process environment.
func settingsFromEnv() (Settings, error) {
	return settingsFrom(os.Getenv)
}

// settingsFrom reads the settings through lookup; a blank variable counts as unset.
func settingsFrom(lookup func(string) string) (Settings, error) {
	value := func(name, fallback string) string {
		if v := strings.TrimSpace(lookup(name)); v != "" {
			return v
		}
		return fallback
	}
	port, err := strconv.Atoi(value("SERVER_PORT", "8093"))
	if err != nil || port < 1 || port > 65535 {
		return Settings{}, fmt.Errorf("SERVER_PORT: %q is not a port", lookup("SERVER_PORT"))
	}
	neighbour := value("EXAMPLES_NEIGHBOUR", "example-d")
	if _, ok := toyOf(neighbour); !ok {
		return Settings{}, fmt.Errorf("EXAMPLES_NEIGHBOUR: %q is not one of example-a, example-b, example-c, example-d",
			neighbour)
	}
	// The library's flag values (true, 1, yes; false, 0, no; case-insensitive); the library refuses any other.
	var throughHub bool
	switch v := strings.ToLower(value("SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB", "false")); v {
	case "true", "1", "yes":
		throughHub = true
	case "false", "0", "no":
	default:
		return Settings{}, fmt.Errorf("SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB: %q is not true or false", v)
	}
	var hubs []string
	for _, url := range strings.Split(value("HUB_HTTP_URL", "http://localhost:7001"), ",") {
		if url = strings.TrimRight(strings.TrimSpace(url), "/"); url != "" {
			hubs = append(hubs, url)
		}
	}
	return Settings{
		Service:              value("SNODRA_SERVICE_NAME", "example-c"),
		Instance:             value("HOSTNAME", "local"),
		Port:                 port,
		Neighbour:            neighbour,
		DatabaseURL:          value("SNODRA_STORE_SQL_URL", "postgres://examples:examples@localhost:5432/example_c"),
		HubHTTPURLs:          hubs,
		HubTokenFile:         value("HUB_WRITE_TOKEN_FILE", ""),
		OTLPEndpoint:         value("SNODRA_OTLP_ENDPOINT", ""),
		PartnerURL:           strings.TrimRight(value("PARTNER_URL", "http://localhost:8095"), "/"),
		PartnerWebhookSecret: value("PARTNER_WEBHOOK_SECRET", "dev-only-partner-webhook-secret"),
		PartnerReplyWebhook: strings.TrimRight(value("PARTNER_REPLY_WEBHOOK",
			fmt.Sprintf("http://localhost:%d/partner/webhook", port)), "/"),
		PartnerTopic: value("PARTNER_TOPIC", "partner.example-c.events"),
		ThroughHub:   throughHub,
	}, nil
}
