//! The service's own settings, from the environment (the library's are `Config::from_env`'s, the SQL store's
//! `SqlxSettings::from_env`'s, Kafka's `KafkaConfig::from_env`'s):
//!
//! | Variable | Default | Meaning |
//! |---|---|---|
//! | `SERVER_PORT` | `8092` | the HTTP port (`8080` in the sandbox) |
//! | `HOSTNAME` | `local` | this instance's host name, the `instance` it writes |
//! | `EXAMPLES_NEIGHBOUR` | `example-c` | the next service in the ring, one of the five |
//! | `DATABASE_URL` | `postgres://examples:examples@localhost:5432/example_b` | PostgreSQL, the message store |
//! | `PARTNER_URL` | `http://localhost:8095` | where the partner is |
//! | `PARTNER_WEBHOOK_SECRET` | `dev-only-partner-webhook-secret` | the shared webhook secret (a dev-only value) |
//! | `PARTNER_REPLY_WEBHOOK` | `http://localhost:<SERVER_PORT>/printer/webhook` | this service's webhook as the partner reaches it |
//! | `PARTNER_TOPIC` | `partner.example-b.events` | this service's reply topic, sent with every job and consumed |

use crate::ring::RING;

/// What [`Settings::from_lookup`] refuses: the variable and why.
#[derive(Debug, PartialEq, Eq)]
pub struct SettingsError(pub String);

impl std::fmt::Display for SettingsError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for SettingsError {}

#[derive(Clone, Debug)]
pub struct Settings {
    /// The service's name, the library's `SNODRA_SERVICE_NAME` (`example-b`).
    pub service: String,
    pub instance: String,
    pub port: u16,
    pub neighbour: String,
    pub database_url: String,
    pub partner: PartnerSettings,
}

/// The partner settings (contracts/partner.md, "Settings of the services").
#[derive(Clone, Debug)]
pub struct PartnerSettings {
    pub url: String,
    pub webhook_secret: String,
    pub reply_webhook: String,
    pub topic: String,
}

impl Settings {
    /// The settings of the service `service` from the process environment.
    pub fn from_env(service: &str) -> Result<Settings, SettingsError> {
        Settings::from_lookup(service, |name| std::env::var(name).ok())
    }

    /// The settings over any variable lookup; a blank variable counts as unset.
    pub fn from_lookup(
        service: &str,
        lookup: impl Fn(&str) -> Option<String>,
    ) -> Result<Settings, SettingsError> {
        let var = |name: &str, default: &str| {
            lookup(name)
                .filter(|v| !v.trim().is_empty())
                .unwrap_or_else(|| default.to_string())
        };
        let port: u16 = var("SERVER_PORT", "8092")
            .parse()
            .map_err(|e| SettingsError(format!("SERVER_PORT is not a port: {e}")))?;
        let neighbour = var("EXAMPLES_NEIGHBOUR", "example-c");
        if !RING.iter().any(|toy| toy.owner == neighbour) {
            let known: Vec<_> = RING.iter().map(|toy| toy.owner).collect();
            return Err(SettingsError(format!(
                "EXAMPLES_NEIGHBOUR: '{neighbour}' is not one of {known:?}"
            )));
        }
        Ok(Settings {
            service: service.to_string(),
            instance: var("HOSTNAME", "local"),
            port,
            neighbour,
            database_url: var(
                "DATABASE_URL",
                "postgres://examples:examples@localhost:5432/example_b",
            ),
            partner: PartnerSettings {
                url: var("PARTNER_URL", "http://localhost:8095"),
                // A dev-only value shared with the sandbox's partner; not a secret.
                webhook_secret: var("PARTNER_WEBHOOK_SECRET", "dev-only-partner-webhook-secret"),
                reply_webhook: var(
                    "PARTNER_REPLY_WEBHOOK",
                    &format!("http://localhost:{port}/printer/webhook"),
                ),
                topic: var("PARTNER_TOPIC", &format!("partner.{service}.events")),
            },
        })
    }
}

#[cfg(test)]
mod tests {
    use std::collections::HashMap;

    use super::{Settings, SettingsError};

    fn settings(vars: &[(&str, &str)]) -> Result<Settings, SettingsError> {
        let vars: HashMap<String, String> = vars
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect();
        Settings::from_lookup("example-b", |name| vars.get(name).cloned())
    }

    #[test]
    fn the_defaults_suit_a_run_on_the_host() {
        let s = settings(&[]).unwrap();
        assert_eq!(s.service, "example-b");
        assert_eq!(s.instance, "local");
        assert_eq!(s.port, 8092);
        assert_eq!(s.neighbour, "example-c");
        assert_eq!(
            s.database_url,
            "postgres://examples:examples@localhost:5432/example_b"
        );
        assert_eq!(s.partner.url, "http://localhost:8095");
        assert_eq!(s.partner.webhook_secret, "dev-only-partner-webhook-secret");
        assert_eq!(
            s.partner.reply_webhook,
            "http://localhost:8092/printer/webhook"
        );
        assert_eq!(s.partner.topic, "partner.example-b.events");
    }

    #[test]
    fn the_variables_win_and_a_blank_one_counts_as_unset() {
        let s = settings(&[
            ("SERVER_PORT", "8080"),
            ("HOSTNAME", "3f2a9c1d0b7e"),
            ("EXAMPLES_NEIGHBOUR", "example-d"),
            ("PARTNER_URL", " "),
        ])
        .unwrap();
        assert_eq!(s.port, 8080);
        assert_eq!(s.instance, "3f2a9c1d0b7e");
        assert_eq!(s.neighbour, "example-d");
        assert_eq!(s.partner.url, "http://localhost:8095");
        assert_eq!(
            s.partner.reply_webhook,
            "http://localhost:8080/printer/webhook"
        );
    }

    #[test]
    fn every_service_of_the_ring_is_accepted_as_a_neighbour() {
        for owner in ["example-a", "example-c", "example-d", "example-e"] {
            assert_eq!(
                settings(&[("EXAMPLES_NEIGHBOUR", owner)]).unwrap().neighbour,
                owner
            );
        }
    }

    #[test]
    fn a_neighbour_outside_the_ring_or_a_port_that_is_none_is_refused() {
        assert!(settings(&[("EXAMPLES_NEIGHBOUR", "example-z")]).is_err());
        assert!(settings(&[("SERVER_PORT", "eighty")]).is_err());
    }
}
