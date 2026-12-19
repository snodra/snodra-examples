//! The edge towards the partner (contracts/partner.md): the HTTP client the sagas' adapters call, the banner saga's
//! adapters, the translator of the partner topic, and the webhook. The partner is the banner saga's printer and the
//! restock saga's supplier (`restock.rs`, whose adapters use the same client); a notification of a job whose id starts
//! with `restock-` is a supplier's delivery (`stock.SupplierDelivered`), any other a printed banner.
//!
//! - **Submit.** `examples.PrintBanner` is handled by an idempotent command handler (`idempotent_command`, its calls
//!   recorded in the message store) that calls `POST /jobs` with `Idempotency-Key` set to the command's
//!   `idempotency-key` header (`<sagaId>:<seq>`, given by the saga relay), so a command the relay sends twice prints
//!   once.
//! - **Poll.** `examples.PollBannerJob` calls `GET /jobs/{jobId}` once per `attempt` and publishes
//!   `examples.BannerPrinted` when the job is `DONE`; a 404 does nothing.
//! - **The partner's errors**: no connection, a 5xx or a 429 are retryable (the relay sends the command again later);
//!   another 4xx is permanent; a connection that broke after the submit went out leaves the outcome unknown (the saga
//!   is told `UNKNOWN_OUTCOME`). A failed poll is always retryable.
//! - **The notification** arrives on the webhook (`POST /printer/webhook`, verified with the library's webhook verifier
//!   on the raw body, then applied once through the library's ingress) or on the partner topic (an external source).
//!   Both feed one external source, [`SOURCE`], de-duplicated by `deliveryId`, so a delivery applies once over both,
//!   and both sagas take their answers from it.

use std::collections::HashMap;
use std::time::Duration;

use axum::Router;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::{HeaderMap, StatusCode};
use axum::routing::post;
use serde::{Deserialize, Serialize};
use snodra_messaging::events::EventBus;
use snodra_messaging::external::webhook;
use snodra_messaging::external::{ExternalRecord, IdempotencyKey, TranslatedEvent};
use snodra_messaging::{Event, MessagingError, SnodraMessagingBuilder};
use snodra_messaging_kafka::KafkaExternalSource;

use crate::http::AppState;
use crate::messages::{BannerPrinted, PollBannerJob, PrintBanner};
use crate::settings::PartnerSettings;
use crate::story_messages::SupplierDelivered;

/// The prefix of a restock job's id (`restock-<restockId>`).
pub const RESTOCK_JOB_PREFIX: &str = "restock-";

/// The external source of the partner's notifications, on the topic and on the webhook alike.
pub const SOURCE: &str = "partner";

/// A job as this service submits it: `replyWebhook` and `replyTopic` tell the partner where to answer.
#[derive(Serialize, Debug, Clone, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct JobRequest {
    pub job_id: String,
    pub name: String,
    pub reply_webhook: String,
    pub reply_topic: String,
}

/// A job as the partner reports it: `PENDING`, then `DONE`.
#[derive(Deserialize, Debug, Clone, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct JobStatus {
    pub job_id: String,
    pub name: String,
    pub status: String,
}

/// What the partner tells its customer when a job is printed, on the webhook and on the topic alike. `deliveryId` is
/// the partner's id of the delivery.
#[derive(Deserialize, Debug, Clone, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct Notification {
    pub delivery_id: String,
    pub job_id: String,
    pub name: String,
}

/// What a notification is to this service: a supplier's delivery (a `restock-` job) or a printed banner.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Answer {
    Delivered(SupplierDelivered),
    Printed(BannerPrinted),
}

impl Notification {
    pub fn printed(&self) -> BannerPrinted {
        BannerPrinted {
            job_id: self.job_id.clone(),
            text: self.name.clone(),
        }
    }

    /// The event the notification becomes: `stock.SupplierDelivered{jobId, sku: name}` for a restock job,
    /// `examples.BannerPrinted{jobId, text: name}` otherwise.
    pub fn answer(&self) -> Answer {
        if self.job_id.starts_with(RESTOCK_JOB_PREFIX) {
            Answer::Delivered(SupplierDelivered {
                job_id: self.job_id.clone(),
                sku: self.name.clone(),
            })
        } else {
            Answer::Printed(self.printed())
        }
    }
}

/// The partner over HTTP (`POST /jobs`, `GET /jobs/{jobId}`): 3 seconds to connect, 5 to read.
#[derive(Clone)]
pub struct Partner {
    http: reqwest::Client,
    url: String,
    reply_webhook: String,
    reply_topic: String,
}

impl Partner {
    pub fn new(settings: &PartnerSettings) -> Result<Partner, MessagingError> {
        let http = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(3))
            .timeout(Duration::from_secs(5))
            // A fresh connection per call: a pooled connection the partner closed while idle must never look like a
            // call that broke midway (an unknown outcome).
            .pool_max_idle_per_host(0)
            .build()
            .map_err(|e| MessagingError::Transport(format!("partner client: {e}")))?;
        Ok(Partner {
            http,
            url: settings.url.trim_end_matches('/').to_string(),
            reply_webhook: settings.reply_webhook.clone(),
            reply_topic: settings.topic.clone(),
        })
    }

    /// The request for the job `job_id` of `name` (a banner's text, a restock's SKU), with this service's reply
    /// targets.
    pub fn job(&self, job_id: &str, name: &str) -> JobRequest {
        JobRequest {
            job_id: job_id.to_string(),
            name: name.to_string(),
            reply_webhook: self.reply_webhook.clone(),
            reply_topic: self.reply_topic.clone(),
        }
    }

    /// Submits `job` under `idempotency_key`: the partner prints once per key however often it is asked.
    pub async fn submit(
        &self,
        job: &JobRequest,
        idempotency_key: &str,
    ) -> Result<(), MessagingError> {
        let sent = self
            .http
            .post(format!("{}/jobs", self.url))
            .header("Idempotency-Key", idempotency_key)
            .json(job)
            .send()
            .await;
        let response = match sent {
            Ok(response) => response,
            Err(e) if e.is_connect() => {
                return Err(MessagingError::RetryableExternal(format!(
                    "the partner could not be reached submitting {}: {e}",
                    job.job_id
                )));
            }
            Err(e) => {
                return Err(MessagingError::UnknownOutcome(format!(
                    "the connection to the partner broke after job {} was sent ({e}): it may or may not print",
                    job.job_id
                )));
            }
        };
        classify(
            response.status().as_u16(),
            &format!("submitting {}", job.job_id),
        )
    }

    /// The partner's view of the job, `None` when it does not know it.
    pub async fn status(&self, job_id: &str) -> Result<Option<JobStatus>, MessagingError> {
        let retryable = |e: reqwest::Error| {
            MessagingError::RetryableExternal(format!(
                "the partner could not be read polling {job_id}: {e}"
            ))
        };
        let response = self
            .http
            .get(self.job_url(job_id)?)
            .send()
            .await
            .map_err(retryable)?;
        let code = response.status().as_u16();
        if code == 404 {
            return Ok(None);
        }
        // A poll can always be repeated: whatever went wrong, it is retryable.
        if !(200..300).contains(&code) {
            return Err(MessagingError::RetryableExternal(format!(
                "the partner answered {code} polling {job_id}"
            )));
        }
        Ok(Some(response.json().await.map_err(retryable)?))
    }

    /// `GET /jobs/{id}` of `job_id`, the id one percent-encoded path segment (it carries the shouted text: a `/`, `?`
    /// or `#` in it must not change the path or add a query).
    fn job_url(&self, job_id: &str) -> Result<reqwest::Url, MessagingError> {
        let invalid = || {
            MessagingError::InvalidMessage(format!(
                "the partner URL {} is not a base URL",
                self.url
            ))
        };
        let mut url = reqwest::Url::parse(&self.url).map_err(|_| invalid())?;
        url.path_segments_mut()
            .map_err(|()| invalid())?
            .pop_if_empty()
            .extend(["jobs", job_id]);
        Ok(url)
    }
}

/// The partner's HTTP status as the adapter's outcome: 2xx done, 429 and 5xx retryable, any other permanent.
fn classify(code: u16, what: &str) -> Result<(), MessagingError> {
    match code {
        200..=299 => Ok(()),
        429 | 500..=599 => Err(MessagingError::RetryableExternal(format!(
            "the partner answered {code} {what}"
        ))),
        _ => Err(MessagingError::RemoteHandler {
            type_name: "partner".to_string(),
            message: format!("the partner refused {what} with {code}"),
            details: Vec::new(),
        }),
    }
}

/// Asks the partner about `job_id` once: the job when it is `DONE`, `None` while it is not (or the partner does not
/// know it).
pub async fn done(partner: &Partner, job_id: &str) -> Result<Option<JobStatus>, MessagingError> {
    Ok(partner
        .status(job_id)
        .await?
        .filter(|job| job.status == "DONE"))
}

/// Publishes the event a poll found (`…Printed`, `stock.SupplierDelivered`) keyed by `key`. The partner was only read:
/// a repeat is safe, so a publish that fails is retryable and the relay sends the poll again, rather than failing the
/// saga.
pub async fn publish_answer<E: Event>(
    events: &EventBus,
    event: &E,
    key: &str,
    job_id: &str,
) -> Result<(), MessagingError> {
    events.publish(event, Some(key)).await.map_err(|e| {
        MessagingError::RetryableExternal(format!(
            "the partner says {job_id} is done but {} could not be published: {e}",
            E::TYPE
        ))
    })
}

/// The banner's poll adapter's body: asks the partner about the job and publishes `BannerPrinted` when it is done.
pub async fn poll(
    partner: &Partner,
    events: &EventBus,
    cmd: &PollBannerJob,
) -> Result<(), MessagingError> {
    if let Some(job) = done(partner, &cmd.job_id).await? {
        let printed = BannerPrinted {
            job_id: job.job_id,
            text: job.name,
        };
        publish_answer(events, &printed, &printed.text, &printed.job_id).await?;
    }
    Ok(())
}

/// The translator of the partner topic: a record becomes its [`Answer`] (`SupplierDelivered` or `BannerPrinted`), with
/// the delivery id as its de-duplication key. A record that is no notification is refused (`InvalidMessage`).
pub fn translate(record: &ExternalRecord) -> Result<Option<TranslatedEvent>, MessagingError> {
    translate_payload(&record.payload)
}

pub fn translate_payload(payload: &[u8]) -> Result<Option<TranslatedEvent>, MessagingError> {
    let notification: Notification = serde_json::from_slice(payload)
        .map_err(|e| MessagingError::InvalidMessage(format!("not a partner notification: {e}")))?;
    let delivery = Some(notification.delivery_id.clone());
    let event = match notification.answer() {
        Answer::Delivered(delivered) => TranslatedEvent::new(&delivered, delivery)?,
        Answer::Printed(printed) => TranslatedEvent::new(&printed, delivery)?,
    };
    Ok(Some(event))
}

/// The webhook's verdict before anything is applied: the notification, or the HTTP status to answer (401 for a missing
/// or wrong secret or signature, 400 for a body that is no notification).
pub fn check_webhook<I, K, V>(
    secret: &str,
    headers: I,
    body: &[u8],
) -> Result<Notification, StatusCode>
where
    I: IntoIterator<Item = (K, V)>,
    K: AsRef<str>,
    V: AsRef<[u8]>,
{
    if !webhook::verify(secret, None, headers, body) {
        return Err(StatusCode::UNAUTHORIZED);
    }
    serde_json::from_slice(body).map_err(|_| StatusCode::BAD_REQUEST)
}

/// The adapters and the partner topic on `builder`.
pub fn register(
    builder: SnodraMessagingBuilder,
    partner: &Partner,
    topic: KafkaExternalSource,
) -> SnodraMessagingBuilder {
    let (submitting, polling) = (partner.clone(), partner.clone());
    let poll_events = builder.events();
    builder
        // The command's `idempotency-key` (`<sagaId>:<seq>`) goes to the partner, which prints once per key.
        .idempotent_command_handler::<PrintBanner, _, _>(
            IdempotencyKey::default(),
            false,
            move |cmd, ctx| {
                let partner = submitting.clone();
                async move {
                    let key = ctx.headers.get("idempotency-key").cloned().ok_or_else(|| {
                        MessagingError::InvalidMessage(format!(
                            "PrintBanner {} arrived without an idempotency-key header",
                            cmd.job_id
                        ))
                    })?;
                    partner
                        .submit(&partner.job(&cmd.job_id, &cmd.text), &key)
                        .await?;
                    tracing::info!("submitted the banner {} to the partner", cmd.job_id);
                    Ok(())
                }
            },
        )
        // One call per attempt number, however often the relay sends it.
        .idempotent_command_handler::<PollBannerJob, _, _>(
            IdempotencyKey::From(|cmd, _| format!("poll:{}:{}", cmd.job_id, cmd.attempt)),
            false,
            move |cmd, _ctx| {
                let (partner, events) = (polling.clone(), poll_events.clone());
                async move { poll(&partner, &events, &cmd).await }
            },
        )
        .external_source(SOURCE, topic, translate)
}

pub fn routes() -> Router<AppState> {
    Router::new().route("/printer/webhook", post(webhook))
}

/// `POST /printer/webhook`: verified on the raw body, then applied once through the library's ingress. No body in the
/// answers: 200 for a new and a repeated delivery, 401 for a bad secret or signature, 400 for a body that is no
/// notification, 500 for any other failure (the partner retries).
async fn webhook(State(state): State<AppState>, headers: HeaderMap, body: Bytes) -> StatusCode {
    let notification = match check_webhook(&state.settings.partner.webhook_secret, &headers, &body)
    {
        Ok(notification) => notification,
        Err(status) => return status,
    };
    let no_headers: HashMap<String, String> = HashMap::new();
    let ingress = state.app.ingress();
    let id = &notification.delivery_id;
    let accepted = match notification.answer() {
        Answer::Delivered(delivered) => ingress.accept(SOURCE, id, &delivered, &no_headers).await,
        Answer::Printed(printed) => ingress.accept(SOURCE, id, &printed, &no_headers).await,
    };
    match accepted {
        Ok(result) => {
            tracing::info!(
                "partner webhook {} for {}: {result:?}",
                notification.delivery_id,
                notification.job_id
            );
            StatusCode::OK
        }
        Err(e) => {
            tracing::warn!(
                "partner webhook {} failed, the partner will retry: {e}",
                notification.delivery_id
            );
            StatusCode::INTERNAL_SERVER_ERROR
        }
    }
}

#[cfg(test)]
mod tests {
    use std::sync::{Arc, Mutex};

    use axum::http::StatusCode;
    use snodra_messaging::MessagingError;
    use snodra_messaging::events::EventBus;

    use super::{Answer, Notification, Partner, check_webhook, classify, poll, translate_payload};
    use crate::messages::{BannerPrinted, PollBannerJob};
    use crate::settings::PartnerSettings;
    use crate::story_messages::SupplierDelivered;

    fn settings(url: &str) -> PartnerSettings {
        PartnerSettings {
            url: url.to_string(),
            webhook_secret: String::new(),
            reply_webhook: "http://example-b:8080/printer/webhook".into(),
            topic: "partner.example-b.events".into(),
        }
    }

    /// A partner on a free loopback port that answers every request with `DONE` and records the path it was asked for.
    async fn done_partner() -> (Partner, Arc<Mutex<Vec<String>>>) {
        let asked = Arc::new(Mutex::new(Vec::new()));
        let seen = Arc::clone(&asked);
        let app = axum::Router::new().fallback(move |uri: axum::http::Uri| {
            let seen = Arc::clone(&seen);
            async move {
                seen.lock().unwrap().push(uri.to_string());
                (
                    [(axum::http::header::CONTENT_TYPE, "application/json")],
                    r#"{"jobId":"banner-x","name":"x","status":"DONE"}"#,
                )
            }
        });
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        tokio::spawn(async move { axum::serve(listener, app).await });
        (Partner::new(&settings(&url)).unwrap(), asked)
    }

    #[tokio::test]
    async fn a_job_id_is_one_encoded_path_segment_of_the_status_request() {
        let (partner, asked) = done_partner().await;
        partner.status("banner-a/b?c#d e").await.unwrap();
        assert_eq!(*asked.lock().unwrap(), ["/jobs/banner-a%2Fb%3Fc%23d%20e"]);
    }

    #[tokio::test]
    async fn a_poll_whose_publish_fails_is_retryable_so_the_saga_keeps_polling() {
        let (partner, _) = done_partner().await;
        let cmd = PollBannerJob {
            job_id: "banner-x".into(),
            attempt: 1,
        };
        // No outbox: the publish fails after the partner said DONE.
        let polled = poll(&partner, &EventBus::new(), &cmd).await;
        assert!(
            matches!(polled, Err(MessagingError::RetryableExternal(_))),
            "{polled:?}"
        );
    }

    #[tokio::test]
    async fn a_partner_that_cannot_be_reached_is_retryable() {
        // Port 1 on loopback: nothing listens, the connection is refused before anything is sent.
        let partner = Partner::new(&settings("http://127.0.0.1:1")).unwrap();
        let job = partner.job("banner-x", "x");
        assert!(matches!(
            partner.submit(&job, "k1").await,
            Err(MessagingError::RetryableExternal(_))
        ));
        assert!(matches!(
            partner.status("banner-x").await,
            Err(MessagingError::RetryableExternal(_))
        ));
    }

    #[test]
    fn the_job_request_names_where_the_partner_answers() {
        let partner = Partner::new(&settings("http://fake-partner:8080/")).unwrap();
        assert_eq!(
            serde_json::to_value(partner.job("banner-poll-1", "poll-1")).unwrap(),
            serde_json::json!({
                "jobId": "banner-poll-1",
                "name": "poll-1",
                "replyWebhook": "http://example-b:8080/printer/webhook",
                "replyTopic": "partner.example-b.events",
            })
        );
    }

    const SECRET: &str = "test-secret";
    const BODY: &[u8] =
        br#"{"deliveryId":"printed-banner-webhook-1","jobId":"banner-webhook-1","name":"webhook-1"}"#;

    #[test]
    fn a_webhook_with_the_shared_secret_is_the_partners_notification() {
        let notification =
            check_webhook(SECRET, [("X-Snodra-Webhook-Secret", SECRET)], BODY).unwrap();
        assert_eq!(
            notification,
            Notification {
                delivery_id: "printed-banner-webhook-1".into(),
                job_id: "banner-webhook-1".into(),
                name: "webhook-1".into(),
            }
        );
        assert_eq!(notification.printed().text, "webhook-1");
    }

    #[test]
    fn a_webhook_signed_with_the_secret_passes_and_any_other_is_401() {
        // HMAC-SHA256 of the body keyed by the secret, lowercase hex.
        let body = br#"{"deliveryId":"printed-g1"}"#;
        let signature = "sha256=9f69fed2d08d376e0365531041e58607a2b2120e6509f22664dbe31be53defc1";
        // Signed correctly but no whole notification: past the 401, refused as a bad body.
        assert_eq!(
            check_webhook(SECRET, [("X-Snodra-Signature", signature)], body),
            Err(StatusCode::BAD_REQUEST)
        );
        assert_eq!(
            check_webhook("another-secret", [("X-Snodra-Signature", signature)], body),
            Err(StatusCode::UNAUTHORIZED)
        );
        assert_eq!(
            check_webhook(SECRET, Vec::<(&str, &str)>::new(), BODY),
            Err(StatusCode::UNAUTHORIZED)
        );
    }

    #[test]
    fn a_topic_record_becomes_banner_printed_deduplicated_by_the_delivery_id() {
        let event = translate_payload(BODY).unwrap().unwrap();
        assert_eq!(event.type_name(), "examples.BannerPrinted");
        assert_eq!(event.dedupe_key(), Some("printed-banner-webhook-1"));
        assert!(matches!(
            translate_payload(b"not json"),
            Err(MessagingError::InvalidMessage(_))
        ));
    }

    #[test]
    fn a_restock_notification_becomes_supplier_delivered() {
        let body =
            br#"{"deliveryId":"printed-restock-r1-k1","jobId":"restock-r1","name":"poll-mug"}"#;
        let event = translate_payload(body).unwrap().unwrap();
        assert_eq!(event.type_name(), "stock.SupplierDelivered");
        assert_eq!(event.dedupe_key(), Some("printed-restock-r1-k1"));
        let notification: Notification = serde_json::from_slice(body).unwrap();
        assert_eq!(
            notification.answer(),
            Answer::Delivered(SupplierDelivered {
                job_id: "restock-r1".into(),
                sku: "poll-mug".into(),
            })
        );
    }

    #[test]
    fn any_other_notification_is_still_a_banner() {
        let event = translate_payload(BODY).unwrap().unwrap();
        assert_eq!(event.type_name(), "examples.BannerPrinted");
        let notification: Notification = serde_json::from_slice(BODY).unwrap();
        assert_eq!(
            notification.answer(),
            Answer::Printed(BannerPrinted {
                job_id: "banner-webhook-1".into(),
                text: "webhook-1".into(),
            })
        );
    }

    #[test]
    fn partner_statuses_are_classified_as_an_adapter_must() {
        assert!(classify(200, "x").is_ok());
        assert!(matches!(
            classify(503, "x"),
            Err(MessagingError::RetryableExternal(_))
        ));
        assert!(matches!(
            classify(429, "x"),
            Err(MessagingError::RetryableExternal(_))
        ));
        assert!(matches!(
            classify(400, "x"),
            Err(MessagingError::RemoteHandler { .. })
        ));
    }
}
