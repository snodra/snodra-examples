//! The HTTP side (contracts/http.md): the state every route shares, the router, `GET /info`, and the error answers.
//!
//! Every error answer is `{"error", "message"}` (except `POST /printer/webhook`, whose answers have no body):
//! `BAD_REQUEST` (400) and `NOT_FOUND` (404) are the service's own; a request through the hub that fails answers the
//! hub's error code name with its status, `UNAVAILABLE` (503) when no hub took it ([`ApiError::from`]).

use std::collections::HashMap;
use std::sync::Arc;

use axum::extract::{FromRequestParts, Query};
use axum::http::StatusCode;
use axum::http::request::Parts;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use serde::Serialize;
use snodra_messaging::{MessagingError, SnodraMessaging};

use crate::audit::Audit;
use crate::banner::BannerOutcomes;
use crate::events::EventsSeen;
use crate::schedule::Schedule;
use crate::settings::Settings;
use crate::shared::Counters;
use crate::{audit, banner, events, facts, partner, ring, schedule, shared, stock};

/// What the routes share; cheap to clone.
#[derive(Clone)]
pub struct AppState {
    pub settings: Arc<Settings>,
    pub app: Arc<SnodraMessaging>,
    /// The library's `hub_always_route_through_hub` (`SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB`), as its `Config` read it.
    pub through_hub: bool,
    pub counters: Arc<Counters>,
    pub seen: EventsSeen,
    pub audit: Audit,
    pub outcomes: BannerOutcomes,
    pub schedule: Arc<Schedule>,
}

/// Every route of the service.
pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/info", get(info))
        .route("/schedule", get(schedule::get_schedule))
        .merge(ring::routes())
        .merge(events::routes())
        .merge(shared::routes())
        .merge(audit::routes())
        .merge(partner::routes())
        .merge(banner::routes())
        .merge(stock::routes())
        .merge(facts::routes())
        .fallback(not_found)
        .with_state(state)
}

/// `GET /info`'s answer.
#[derive(Serialize, Debug, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct Info {
    pub service: String,
    pub language: &'static str,
    pub library: &'static str,
    pub library_version: String,
    pub instance: String,
    pub neighbour: String,
    pub rejection: Option<String>,
    pub through_hub: bool,
}

/// The library's version as the build resolved it: the one it announces to the hub (`snodra-messaging-rs/<version>`).
pub fn library_version() -> String {
    let client = snodra_messaging::hub::CLIENT_VERSION;
    client
        .split_once('/')
        .map(|(_, version)| version)
        .unwrap_or(client)
        .to_string()
}

/// `GET /info`: `rejection` is the message of the newest refusal of this instance's `Register` by any hub since it
/// started (the library keeps it after the hub accepts again), or `null`; `throughHub` whether the library sends
/// every command and query through a hub.
async fn info(state: axum::extract::State<AppState>) -> Json<Info> {
    let rejection = state
        .app
        .latest_rejection()
        .map(|r| r.description.unwrap_or(r.code));
    Json(Info {
        service: state.settings.service.clone(),
        language: "rust",
        library: "snodra-messaging",
        library_version: library_version(),
        instance: state.settings.instance.clone(),
        neighbour: state.settings.neighbour.clone(),
        rejection,
        through_hub: state.through_hub,
    })
}

async fn not_found() -> ApiError {
    ApiError::not_found("no such resource")
}

/// An error answer: its status, its `error` code and its `message` (for people).
#[derive(Debug, PartialEq, Eq)]
pub struct ApiError {
    pub status: StatusCode,
    pub code: &'static str,
    pub message: String,
}

#[derive(Serialize)]
struct ErrorBody<'a> {
    error: &'a str,
    message: &'a str,
}

impl ApiError {
    pub fn bad_request(message: impl Into<String>) -> ApiError {
        ApiError {
            status: StatusCode::BAD_REQUEST,
            code: "BAD_REQUEST",
            message: message.into(),
        }
    }

    pub fn not_found(message: impl Into<String>) -> ApiError {
        ApiError {
            status: StatusCode::NOT_FOUND,
            code: "NOT_FOUND",
            message: message.into(),
        }
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let body = ErrorBody {
            error: self.code,
            message: &self.message,
        };
        (self.status, Json(body)).into_response()
    }
}

/// A failed request through the hub: the hub's error code name (contracts/http.md, "Errors") and its status. A handler
/// failure arrives as `RemoteHandler` (`HANDLER_ERROR`, also for a reply without a code); `HubUnavailable` (never
/// written to a hub) and `HubConnectionLost` (its hub stream broke) are the service's own `UNAVAILABLE`; anything else
/// has no code.
impl From<MessagingError> for ApiError {
    fn from(e: MessagingError) -> ApiError {
        let (status, code) = match &e {
            MessagingError::NoHandler { .. } => (StatusCode::SERVICE_UNAVAILABLE, "NO_HANDLER"),
            MessagingError::Timeout(_) => (StatusCode::GATEWAY_TIMEOUT, "TIMEOUT"),
            MessagingError::HandlerDisconnected(_) => {
                (StatusCode::SERVICE_UNAVAILABLE, "HANDLER_DISCONNECTED")
            }
            MessagingError::RemoteHandler { .. } => (StatusCode::BAD_GATEWAY, "HANDLER_ERROR"),
            MessagingError::Unauthenticated(_) => (StatusCode::BAD_GATEWAY, "UNAUTHENTICATED"),
            MessagingError::InvalidMessage(_) => (StatusCode::BAD_GATEWAY, "INVALID_REQUEST"),
            MessagingError::AccessDenied(_) => (StatusCode::FORBIDDEN, "PERMISSION_DENIED"),
            MessagingError::HandlerBusy { .. } => {
                (StatusCode::SERVICE_UNAVAILABLE, "RESOURCE_EXHAUSTED")
            }
            MessagingError::Cancelled(_) => (StatusCode::BAD_GATEWAY, "CANCELLED"),
            MessagingError::HubUnavailable(_) | MessagingError::HubConnectionLost(_) => {
                (StatusCode::SERVICE_UNAVAILABLE, "UNAVAILABLE")
            }
            _ => (StatusCode::BAD_GATEWAY, "ERROR_CODE_UNSPECIFIED"),
        };
        ApiError {
            status,
            code,
            message: e.to_string(),
        }
    }
}

/// The query parameters of a request; a query string that cannot be read is a 400 `BAD_REQUEST`.
pub struct Params(pub HashMap<String, String>);

impl<S: Send + Sync> FromRequestParts<S> for Params {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Params, ApiError> {
        Query::<HashMap<String, String>>::from_request_parts(parts, state)
            .await
            .map(|Query(params)| Params(params))
            .map_err(|e| ApiError::bad_request(e.body_text()))
    }
}

impl Params {
    /// The value of `name`, `None` when it is absent or empty.
    pub fn get(&self, name: &str) -> Option<&str> {
        self.0
            .get(name)
            .map(String::as_str)
            .filter(|v| !v.is_empty())
    }

    /// `name` as a string that is not blank; `default` when absent (`None`: it is required).
    pub fn text(&self, name: &str, default: Option<&str>) -> Result<String, ApiError> {
        let value = match self.0.get(name) {
            Some(value) => value.as_str(),
            None => default.ok_or_else(|| ApiError::bad_request(format!("{name} is required")))?,
        };
        if value.trim().is_empty() {
            return Err(ApiError::bad_request(format!("{name} must not be blank")));
        }
        Ok(value.to_string())
    }

    /// `name` as an integer of at least `min`; `default` when absent.
    pub fn int(&self, name: &str, default: i64, min: i64) -> Result<i64, ApiError> {
        let value = match self.0.get(name) {
            None => default,
            Some(raw) => raw
                .trim()
                .parse::<i64>()
                .map_err(|_| ApiError::bad_request(format!("{name} must be a number")))?,
        };
        if value < min {
            return Err(ApiError::bad_request(format!(
                "{name} must be at least {min}"
            )));
        }
        Ok(value)
    }
}

/// A request body's integer field (contracts/http.md, head of the page), for `#[serde(deserialize_with = "integer")]`:
/// any JSON number with an integral value (`3`, `3.0`, `3e0`, as JSON Schema's `integer`) within a 32-bit signed
/// integer. A number with a fractional part, one beyond `i32` (above 2147483647), a string, a boolean and `null` are
/// refused (the body is then a 400).
pub fn integer<'de, D: serde::Deserializer<'de>>(deserializer: D) -> Result<i64, D::Error> {
    use serde::Deserialize;
    use serde::de::Error;
    let number = serde_json::Number::deserialize(deserializer)?;
    let too_large = || D::Error::custom(format!("{number} is too large"));
    if let Some(n) = number.as_i64() {
        return i32::try_from(n).map(i64::from).map_err(|_| too_large());
    }
    match number.as_f64() {
        Some(f) if f.fract() == 0.0 && (f64::from(i32::MIN)..=f64::from(i32::MAX)).contains(&f) => {
            Ok(f as i64)
        }
        Some(f) if f.fract() == 0.0 => Err(too_large()),
        _ => Err(D::Error::custom(format!("{number} is not an integer"))),
    }
}

/// `value` converted to `T`, or a 400 saying `name` is too large.
pub fn fits<T: TryFrom<i64>>(name: &str, value: i64) -> Result<T, ApiError> {
    T::try_from(value).map_err(|_| ApiError::bad_request(format!("{name} is too large")))
}

/// The `value` of a request body `{"value": "..."}`: a JSON string that is not blank.
pub fn body_value(body: &[u8]) -> Result<String, ApiError> {
    let json: serde_json::Value = serde_json::from_slice(body)
        .map_err(|e| ApiError::bad_request(format!("the body is not JSON: {e}")))?;
    let value = json
        .get("value")
        .and_then(serde_json::Value::as_str)
        .ok_or_else(|| ApiError::bad_request("value must be a JSON string"))?;
    if value.trim().is_empty() {
        return Err(ApiError::bad_request("value must not be blank"));
    }
    Ok(value.to_string())
}

#[cfg(test)]
mod tests {
    use std::collections::HashMap;

    use axum::http::StatusCode;
    use snodra_messaging::MessagingError;

    use super::{ApiError, Params, body_value, library_version};

    fn params(pairs: &[(&str, &str)]) -> Params {
        Params(
            pairs
                .iter()
                .map(|(k, v)| (k.to_string(), v.to_string()))
                .collect::<HashMap<_, _>>(),
        )
    }

    #[test]
    fn the_library_version_is_major_minor_patch() {
        let version = library_version();
        let parts: Vec<_> = version.split('.').collect();
        assert_eq!(parts.len(), 3, "{version}");
        assert!(parts.iter().all(|p| p.parse::<u32>().is_ok()), "{version}");
    }

    #[test]
    fn hub_errors_answer_their_code_and_status() {
        let cases = [
            (MessagingError::no_handler("t"), 503, "NO_HANDLER"),
            (MessagingError::Timeout("t".into()), 504, "TIMEOUT"),
            (
                MessagingError::HandlerDisconnected("t".into()),
                503,
                "HANDLER_DISCONNECTED",
            ),
            (
                MessagingError::RemoteHandler {
                    type_name: "t".into(),
                    message: "boom".into(),
                    details: vec![],
                },
                502,
                "HANDLER_ERROR",
            ),
            (
                MessagingError::Unauthenticated("x".into()),
                502,
                "UNAUTHENTICATED",
            ),
            (
                MessagingError::InvalidMessage("x".into()),
                502,
                "INVALID_REQUEST",
            ),
            (
                MessagingError::AccessDenied("x".into()),
                403,
                "PERMISSION_DENIED",
            ),
            (
                MessagingError::HandlerBusy {
                    type_name: "t".into(),
                    reason: None,
                },
                503,
                "RESOURCE_EXHAUSTED",
            ),
            (MessagingError::Cancelled("x".into()), 502, "CANCELLED"),
            (
                MessagingError::HubUnavailable("x".into()),
                503,
                "UNAVAILABLE",
            ),
            (
                MessagingError::HubConnectionLost("x".into()),
                503,
                "UNAVAILABLE",
            ),
            (
                MessagingError::Storage("x".into()),
                502,
                "ERROR_CODE_UNSPECIFIED",
            ),
        ];
        for (error, status, code) in cases {
            let api = ApiError::from(error);
            assert_eq!((api.status.as_u16(), api.code), (status, code));
        }
    }

    #[test]
    fn a_parameter_is_read_with_its_default_and_refused_when_out_of_range() {
        let p = params(&[
            ("count", "3"),
            ("credit", "0"),
            ("take", "x"),
            ("item", " "),
        ]);
        assert_eq!(p.int("count", 10, 0), Ok(3));
        assert_eq!(p.int("maxResults", 0, 0), Ok(0));
        assert_eq!(
            p.int("credit", 64, 1).unwrap_err().status,
            StatusCode::BAD_REQUEST
        );
        assert_eq!(p.int("take", 0, 0).unwrap_err().code, "BAD_REQUEST");
        assert_eq!(
            p.text("item", Some("widget")).unwrap_err().code,
            "BAD_REQUEST"
        );
        assert_eq!(p.text("other", Some("widget")), Ok("widget".to_string()));
        assert_eq!(p.text("name", None).unwrap_err().code, "BAD_REQUEST");
    }

    #[test]
    fn a_value_is_a_json_string_that_is_not_blank() {
        assert_eq!(body_value(br#"{"value":"Ada"}"#), Ok("Ada".to_string()));
        for body in [
            &br#"{"value":" "}"#[..],
            br#"{"value":3}"#,
            br#"{}"#,
            b"not json",
        ] {
            assert_eq!(body_value(body).unwrap_err().code, "BAD_REQUEST");
        }
    }
}
