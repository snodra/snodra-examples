//! The `audit` processor and the administration of its dead letters (contracts/http.md, "Audit").
//!
//! `audit` is a named event processor: its own Kafka consumer (group `example-b.audit`), its own markers and dead
//! letters. It consumes every service's `examples.AuditNote`. Its handler fails on a note whose text starts with
//! `fail-` (always) or with `poison` while the failure switch is on: after the library's attempts the note becomes a
//! dead letter, and the later notes of its key are parked behind it (`SEQUENCED`) while other keys flow. A second
//! handler, registered with `disallow_replay`, stands for a side effect that must happen once (it would notify
//! someone): a reset replays the first handler, never it. The reset handler records each reset before the replay.
//!
//! The HTTP side publishes notes, flips the switch, lists what was handled, notified and reset, and works the dead
//! letters through the library's `DeadLetters`. The sandbox is closed; a real service puts its own authorization in
//! front of such endpoints.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use axum::body::Bytes;
use axum::extract::{Path, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use snodra_messaging::event_store::ResetTarget;
use snodra_messaging::processors::{EventOptions, ResetContext, RetryAllResult, RetryResult};
use snodra_messaging::store::DeadLetter;
use snodra_messaging::{MessagingError, SnodraMessagingBuilder};

use crate::http::{ApiError, AppState, Params, fits};
use crate::messages::{AuditNote, now};

/// The processor's name.
pub const PROCESSOR: &str = "audit";
/// A note whose text starts with this always fails.
const FAIL: &str = "fail-";
/// While the switch is on, a note whose text starts with this fails.
const POISON: &str = "poison";

/// What the `audit` processor handled, notified and reset, and its failure switch; cheap to clone.
#[derive(Clone, Default)]
pub struct Audit(Arc<Inner>);

#[derive(Default)]
struct Inner {
    failing: AtomicBool,
    handled: Mutex<Vec<AuditNote>>,
    notified: Mutex<Vec<AuditNote>>,
    resets: Mutex<Vec<ResetView>>,
}

/// One reset as `GET /audit/resets` shows it.
#[derive(Serialize, Debug, Clone, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ResetView {
    pub operation_id: String,
    /// `earliest`, `latest`, `timestamp <ms>` or `offsets {<partition>=<offset>, ...}`.
    pub target: String,
    pub ranges: Vec<RangeView>,
}

/// A replayed range on Kafka: offsets `from <= offset < until` of `partition`.
#[derive(Serialize, Debug, Clone, PartialEq, Eq)]
pub struct RangeView {
    pub partition: i64,
    pub from: i64,
    pub until: i64,
}

impl From<&ResetContext> for ResetView {
    fn from(ctx: &ResetContext) -> ResetView {
        let target = match &ctx.target {
            ResetTarget::Earliest => "earliest".to_string(),
            ResetTarget::Latest => "latest".to_string(),
            ResetTarget::Timestamp(ms) => format!("timestamp {ms}"),
            ResetTarget::Positions(all) => format!(
                "offsets {{{}}}",
                all.iter()
                    .map(|(p, o)| format!("{p}={o}"))
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
        };
        // On Kafka a segment is a partition and a position an offset, both decimal.
        let number = |text: &str| text.parse::<i64>().unwrap_or(-1);
        ResetView {
            operation_id: ctx.operation_id.clone(),
            target,
            ranges: ctx
                .ranges
                .iter()
                .map(|r| RangeView {
                    partition: number(&r.segment),
                    from: number(&r.from),
                    until: number(&r.until),
                })
                .collect(),
        }
    }
}

/// The `audit` processor's handlers on `builder`: the handler, the replay-free notifier and the reset handler.
pub fn register(builder: SnodraMessagingBuilder, audit: &Audit) -> SnodraMessagingBuilder {
    let (handler, notifier, resets) = (audit.clone(), audit.clone(), audit.clone());
    builder
        .event_handler_with::<AuditNote, _, _>(
            EventOptions::new().processing_group(PROCESSOR),
            move |note, _ctx| {
                let handled = handler.handle(note);
                async move { handled }
            },
        )
        .event_handler_with::<AuditNote, _, _>(
            EventOptions::new()
                .processing_group(PROCESSOR)
                .disallow_replay(),
            move |note, _ctx| {
                notifier.notify(note);
                async { Ok(()) }
            },
        )
        .reset_handler(PROCESSOR, move |ctx| {
            resets.reset(&ctx);
            async { Ok(()) }
        })
}

impl Audit {
    /// The processor's handler: fails a `fail-` note, and a `poison` note while the switch is on; records the others.
    pub fn handle(&self, note: AuditNote) -> Result<(), MessagingError> {
        let failure = if note.text.starts_with(FAIL) {
            Some(format!("the note {} fails on purpose", note.text))
        } else if self.0.failing.load(Ordering::Relaxed) && note.text.starts_with(POISON) {
            Some(format!(
                "the audit processor is failing on demand (key={} text={})",
                note.key, note.text
            ))
        } else {
            None
        };
        if let Some(message) = failure {
            return Err(MessagingError::RemoteHandler {
                type_name: "examples.AuditNote".to_string(),
                message,
                details: vec![],
            });
        }
        tracing::info!("audited key={} text={}", note.key, note.text);
        lock(&self.0.handled).push(note);
        Ok(())
    }

    pub fn set_failing(&self, on: bool) {
        self.0.failing.store(on, Ordering::Relaxed);
    }

    pub fn failing(&self) -> bool {
        self.0.failing.load(Ordering::Relaxed)
    }

    pub fn handled(&self) -> Vec<AuditNote> {
        lock(&self.0.handled).clone()
    }

    /// The second handler: each note once, also when the processor attempts the note again after the first handler
    /// failed on it.
    pub fn notify(&self, note: AuditNote) {
        let mut notified = lock(&self.0.notified);
        if !notified.contains(&note) {
            notified.push(note);
        }
    }

    pub fn notified(&self) -> Vec<AuditNote> {
        lock(&self.0.notified).clone()
    }

    /// The reset handler: records the reset (it keeps no projection to clear).
    pub fn reset(&self, ctx: &ResetContext) {
        let view = ResetView::from(ctx);
        tracing::info!(
            "audit reset {} to {}, replaying {} range(s)",
            view.operation_id,
            view.target,
            view.ranges.len()
        );
        lock(&self.0.resets).push(view);
    }

    pub fn resets(&self) -> Vec<ResetView> {
        lock(&self.0.resets).clone()
    }
}

fn lock<T>(mutex: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|p| p.into_inner())
}

/// One dead letter: what it is, why it is parked and what it waits behind.
#[derive(Serialize, Debug, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct LetterView {
    pub id: String,
    pub processor: String,
    pub key: Option<String>,
    pub event_type: Option<String>,
    pub reason: &'static str,
    pub attempts: i32,
    pub error: String,
    pub blocked_by: Option<String>,
}

impl From<DeadLetter> for LetterView {
    fn from(letter: DeadLetter) -> LetterView {
        LetterView {
            id: letter.id,
            processor: letter.processor,
            key: letter.key,
            event_type: letter.event_type,
            reason: letter.reason.as_str(),
            attempts: letter.attempts,
            error: format!("{}: {}", letter.error.type_name, letter.error.message),
            blocked_by: letter.blocked_by,
        }
    }
}

/// What a retry did: the `result` and its `detail` (the failure, the blocking letter, the versions).
#[derive(Serialize, Debug, PartialEq, Eq)]
pub struct RetryView {
    pub result: &'static str,
    pub detail: Option<String>,
}

impl From<RetryResult> for RetryView {
    fn from(result: RetryResult) -> RetryView {
        let (result, detail) = match result {
            RetryResult::Retried => ("Retried", None),
            RetryResult::Duplicate => ("Duplicate", None),
            RetryResult::Failed(message) => ("Failed", Some(message)),
            RetryResult::Blocked(head) => ("Blocked", Some(head)),
            RetryResult::NotRetriable => ("NotRetriable", None),
            RetryResult::NotFound => ("NotFound", None),
            RetryResult::Skipped {
                letter_version,
                consumed_version,
            } => (
                "Skipped",
                Some(format!(
                    "letter is version {letter_version}, the processor consumes version {consumed_version}"
                )),
            ),
        };
        RetryView { result, detail }
    }
}

/// `POST /audit/dead-letters/retry-all`'s answer.
#[derive(Serialize, Debug, PartialEq, Eq)]
pub struct RetryAllView {
    pub retried: u64,
    pub failed: u64,
    pub blocked: u64,
    pub skipped: u64,
}

impl From<RetryAllResult> for RetryAllView {
    fn from(r: RetryAllResult) -> RetryAllView {
        RetryAllView {
            retried: r.retried,
            failed: r.failed,
            blocked: r.blocked,
            skipped: r.skipped,
        }
    }
}

/// A failure of the dead-letter API: a processor this instance does not run (`InvalidMessage`) is the caller's
/// mistake, a 400; anything else is mapped as a failed request.
fn admin(e: MessagingError) -> ApiError {
    match e {
        MessagingError::InvalidMessage(message) => ApiError::bad_request(message),
        other => other.into(),
    }
}

pub fn routes() -> Router<AppState> {
    Router::new()
        .route("/audit/notes", post(publish))
        .route("/audit/failing", post(failing))
        .route("/audit/handled", get(handled))
        .route("/audit/notified", get(notified))
        .route("/audit/resets", get(resets))
        .route("/audit/dead-letters", get(list))
        .route("/audit/dead-letters/count", get(count))
        .route("/audit/dead-letters/retry-all", post(retry_all))
        .route("/audit/dead-letters/{id}/retry", post(retry))
        .route("/audit/dead-letters/{id}", delete(discard))
}

#[derive(Deserialize)]
struct NoteRequest {
    key: String,
    text: String,
}

async fn publish(State(state): State<AppState>, body: Bytes) -> Result<Response, ApiError> {
    let request: NoteRequest = serde_json::from_slice(&body)
        .map_err(|e| ApiError::bad_request(format!("the body is no note: {e}")))?;
    if request.key.trim().is_empty() {
        return Err(ApiError::bad_request("key must not be blank"));
    }
    let note = publish_note(&state, request.key, request.text).await?;
    Ok((StatusCode::ACCEPTED, Json(note)).into_response())
}

/// Publishes an `examples.AuditNote` with `at` now, keyed by `key`: `POST /audit/notes`, and the built-in schedule.
pub async fn publish_note(
    state: &AppState,
    key: String,
    text: String,
) -> Result<AuditNote, ApiError> {
    let note = AuditNote {
        key,
        text,
        at: now(),
    };
    state.app.events().publish(&note, Some(&note.key)).await?;
    Ok(note)
}

async fn failing(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<serde_json::Value>, ApiError> {
    let on = match params.0.get("on").map(String::as_str) {
        Some("true") => true,
        Some("false") => false,
        _ => return Err(ApiError::bad_request("on must be true or false")),
    };
    state.audit.set_failing(on);
    Ok(Json(
        serde_json::json!({ "failing": state.audit.failing() }),
    ))
}

async fn handled(State(state): State<AppState>) -> Json<Vec<AuditNote>> {
    Json(state.audit.handled())
}

async fn notified(State(state): State<AppState>) -> Json<Vec<AuditNote>> {
    Json(state.audit.notified())
}

async fn resets(State(state): State<AppState>) -> Json<Vec<ResetView>> {
    Json(state.audit.resets())
}

async fn list(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<Vec<LetterView>>, ApiError> {
    let limit = fits("limit", params.int("limit", 100, 1)?)?;
    let letters = state
        .app
        .dead_letters()
        .list(params.get("processor"), limit)
        .await
        .map_err(admin)?;
    Ok(Json(letters.into_iter().map(LetterView::from).collect()))
}

async fn count(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<serde_json::Value>, ApiError> {
    let count = state
        .app
        .dead_letters()
        .count(params.get("processor"))
        .await
        .map_err(admin)?;
    Ok(Json(serde_json::json!({ "count": count })))
}

/// Always 200 with the result in the body, an unknown letter included (`NotFound`).
async fn retry(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> Result<Json<RetryView>, ApiError> {
    let result = state.app.dead_letters().retry(&id).await.map_err(admin)?;
    Ok(Json(RetryView::from(result)))
}

async fn retry_all(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<RetryAllView>, ApiError> {
    let processor = params.get("processor").unwrap_or(PROCESSOR);
    let result = state
        .app
        .dead_letters()
        .retry_all(processor)
        .await
        .map_err(admin)?;
    Ok(Json(RetryAllView::from(result)))
}

/// 200 with no body; 404 `NOT_FOUND` when there is no such letter.
async fn discard(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> Result<StatusCode, ApiError> {
    if state.app.dead_letters().discard(&id).await.map_err(admin)? {
        Ok(StatusCode::OK)
    } else {
        Err(ApiError::not_found(format!("no dead letter {id}")))
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;
    use snodra_messaging::MessagingError;
    use snodra_messaging::event_store::{ReplayRange, ResetTarget};
    use snodra_messaging::processors::{ResetContext, RetryResult};
    use snodra_messaging::store::{DeadLetter, DeadLetterError, DeadLetterReason};

    use super::{Audit, LetterView, RetryView, admin};
    use crate::messages::AuditNote;

    fn note(key: &str, text: &str) -> AuditNote {
        AuditNote {
            key: key.into(),
            text: text.into(),
            at: "2026-11-30T12:00:00.123Z".into(),
        }
    }

    #[test]
    fn a_fail_note_always_fails_and_is_not_recorded() {
        let audit = Audit::default();
        let error = audit.handle(note("k1", "fail-1")).unwrap_err();
        assert!(
            matches!(error, MessagingError::RemoteHandler { .. }),
            "{error:?}"
        );
        assert_eq!(error.to_string(), "the note fail-1 fails on purpose");
        assert!(audit.handled().is_empty());
    }

    #[test]
    fn a_poison_note_fails_only_while_the_switch_is_on() {
        let audit = Audit::default();
        audit.handle(note("k1", "poison-1")).unwrap();
        audit.set_failing(true);
        assert!(audit.handle(note("k1", "poison-2")).is_err());
        audit.handle(note("k2", "fine")).unwrap();
        audit.set_failing(false);
        audit.handle(note("k1", "poison-2")).unwrap();
        let texts: Vec<_> = audit.handled().into_iter().map(|n| n.text).collect();
        assert_eq!(texts, ["poison-1", "fine", "poison-2"]);
    }

    #[test]
    fn a_note_is_notified_once_however_often_it_is_attempted() {
        let audit = Audit::default();
        audit.notify(note("k1", "fail-1"));
        audit.notify(note("k1", "fail-1"));
        audit.notify(note("k2", "hello"));
        assert_eq!(audit.notified().len(), 2);
        assert!(audit.handled().is_empty());
    }

    #[test]
    fn a_reset_is_shown_with_its_target_and_ranges() {
        let audit = Audit::default();
        let ctx = |target| ResetContext {
            processor: "audit".into(),
            operation_id: "op-1".into(),
            target,
            ranges: vec![ReplayRange {
                source: "snodra.events".into(),
                segment: "1".into(),
                from: "3".into(),
                until: "9".into(),
            }],
        };
        audit.reset(&ctx(ResetTarget::Earliest));
        audit.reset(&ctx(ResetTarget::Positions(vec![
            ("0".into(), "12".into()),
            ("1".into(), "3".into()),
        ])));
        audit.reset(&ctx(ResetTarget::Timestamp(1700)));
        let views = serde_json::to_value(audit.resets()).unwrap();
        assert_eq!(
            views[0],
            json!({"operationId": "op-1", "target": "earliest", "ranges": [{"partition": 1, "from": 3, "until": 9}]})
        );
        assert_eq!(views[1]["target"], "offsets {0=12, 1=3}");
        assert_eq!(views[2]["target"], "timestamp 1700");
    }

    #[test]
    fn a_retry_is_shown_by_result_name_with_its_detail() {
        let view = |r: RetryResult| serde_json::to_value(RetryView::from(r)).unwrap();
        assert_eq!(
            view(RetryResult::Retried),
            json!({"result": "Retried", "detail": null})
        );
        assert_eq!(
            view(RetryResult::Failed("boom".into())),
            json!({"result": "Failed", "detail": "boom"})
        );
        assert_eq!(view(RetryResult::Blocked("a".into()))["detail"], "a");
        assert_eq!(view(RetryResult::NotFound)["result"], "NotFound");
        assert_eq!(
            view(RetryResult::Skipped {
                letter_version: 2,
                consumed_version: 1
            })["detail"],
            "letter is version 2, the processor consumes version 1"
        );
    }

    #[test]
    fn a_letter_is_shown_with_its_reason_error_and_head() {
        let letter = DeadLetter {
            id: "audit:snodra.events:0:43".into(),
            processor: "audit".into(),
            source: "snodra.events".into(),
            segment: "0".into(),
            position: "43".into(),
            key: Some("k2".into()),
            event_id: None,
            event_type: Some("examples.AuditNote".into()),
            headers: Default::default(),
            payload: Vec::new(),
            reason: DeadLetterReason::Sequenced,
            error: DeadLetterError::new("Sequenced", "an earlier letter"),
            blocked_by: Some("audit:snodra.events:0:42".into()),
            attempts: 0,
            parked_at_ms: 1_796_040_000_000,
            last_attempt_at_ms: 1_796_040_000_000,
            expire_at_ms: 1_798_632_000_000,
            replay: false,
        };
        assert_eq!(
            serde_json::to_value(LetterView::from(letter)).unwrap(),
            json!({
                "id": "audit:snodra.events:0:43", "processor": "audit", "key": "k2",
                "eventType": "examples.AuditNote", "reason": "SEQUENCED", "attempts": 0,
                "error": "Sequenced: an earlier letter", "blockedBy": "audit:snodra.events:0:42",
            })
        );
    }

    #[test]
    fn an_unknown_processor_is_a_bad_request() {
        assert_eq!(
            admin(MessagingError::InvalidMessage("no processor x".into())).code,
            "BAD_REQUEST"
        );
        assert_eq!(
            admin(MessagingError::Storage("down".into())).code,
            "ERROR_CODE_UNSPECIFIED"
        );
    }
}
