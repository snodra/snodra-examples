//! The shared queries (contracts/messages.md, "Shared queries"), which all five services serve, and their caller side
//! (contracts/http.md, "Shared queries"):
//!
//! - `examples.Inventory` (`shared_query`): `GET /inventory` sends it as a point query, `GET /scatter/inventory` as a
//!   scatter-gather to every live instance of every service;
//! - `examples.Rows` (`shared_streaming_query`): `GET /stream/rows` streams it from one instance and collects it;
//! - `examples.WatchCounter` (`shared_subscription_query`) on the in-memory [`Counters`]: `GET /subscribe/counter`
//!   subscribes, `POST /counters/{name}/increment` adds one to this instance's counter and emits the change;
//! - `examples.OpenSubscriptions` (`shared_query`): `GET /subscribe/open` gathers it from every instance.

use std::collections::HashMap;
use std::sync::atomic::{AtomicI64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::extract::{Path, State};
use axum::routing::{get, post};
use axum::{Json, Router};
use futures::StreamExt;
use futures::stream::BoxStream;
use serde::Serialize;
use snodra_messaging::hub::{ScatterOptions, ScatterPart};
use snodra_messaging::{
    MessagingError, Query, QueryUpdateEmitter, SendOptions, SnodraMessagingBuilder, StreamOptions,
    SubscriptionOptions, SubscriptionQuery,
};

use crate::http::{ApiError, AppState, Params, fits};
use crate::messages::{
    Counter, CounterChanged, Inventory, InventoryLevel, OpenSubscriptions, Row, Rows,
    SubscriptionCount, WatchCounter,
};

/// example-b's fixed `InventoryLevel.count`.
pub const INVENTORY_COUNT: i64 = 3;
/// The deadline of a whole scatter-gather.
pub const GATHER_DEADLINE: Duration = Duration::from_secs(3);
/// The stream's idle timeout: the hub ends it with `TIMEOUT` when no row arrives within it.
pub const STREAM_IDLE_TIMEOUT: Duration = Duration::from_secs(5);

/// The rows `1..=count` of `service` / `instance`, lazily (one per pull, so the library's credits hold the handler
/// back). With `fail_at > 0` the item of that row is an error (`HANDLER_ERROR` "Rows failed at row <n>") and the
/// stream ends there.
pub fn rows(
    service: &str,
    instance: &str,
    count: i32,
    fail_at: i32,
) -> BoxStream<'static, Result<Row, MessagingError>> {
    let (service, instance) = (service.to_string(), instance.to_string());
    // The state is the next row, `None` once there is none (after the error, and past `i32::MAX`).
    Box::pin(futures::stream::unfold(Some(1), move |n| {
        let (service, instance) = (service.clone(), instance.clone());
        async move {
            let n = n?;
            if n > count {
                None
            } else if fail_at > 0 && n == fail_at {
                let error = MessagingError::RemoteHandler {
                    type_name: "examples.Rows".to_string(),
                    message: format!("Rows failed at row {n}"),
                    details: vec![],
                };
                Some((Err(error), None))
            } else {
                let row = Row {
                    service,
                    instance,
                    n,
                };
                Some((Ok(row), n.checked_add(1)))
            }
        }
    }))
}

/// The in-memory counters of `examples.WatchCounter`, one per name. `increment` adds one and hands the change to its
/// `notify` **while holding the lock**, so two increments are emitted in the order of their values.
pub struct Counters {
    service: String,
    instance: String,
    values: Mutex<HashMap<String, i64>>,
}

impl Counters {
    pub fn new(service: &str, instance: &str) -> Counters {
        Counters {
            service: service.to_string(),
            instance: instance.to_string(),
            values: Mutex::new(HashMap::new()),
        }
    }

    fn counter(&self, name: &str, value: i64) -> Counter {
        Counter {
            service: self.service.clone(),
            instance: self.instance.clone(),
            name: name.to_string(),
            value,
        }
    }

    /// The current value of `name` (0 for a name nobody incremented): a subscription's initial result.
    pub fn current(&self, name: &str) -> Counter {
        let values = self.values.lock().unwrap_or_else(|p| p.into_inner());
        self.counter(name, values.get(name).copied().unwrap_or(0))
    }

    /// Adds one to `name`, hands the change to `notify` (which must not block), returns the counter.
    pub fn increment(&self, name: &str, notify: impl FnOnce(&CounterChanged)) -> Counter {
        let mut values = self.values.lock().unwrap_or_else(|p| p.into_inner());
        let value = values.entry(name.to_string()).or_insert(0);
        *value += 1;
        let counter = self.counter(name, *value);
        notify(&CounterChanged {
            service: counter.service.clone(),
            instance: counter.instance.clone(),
            name: counter.name.clone(),
            value: counter.value,
        });
        counter
    }
}

/// The five shared queries' handlers on `builder`. `counters` keeps the counters this instance serves.
pub fn register(
    builder: SnodraMessagingBuilder,
    service: &str,
    instance: &str,
    counters: &Arc<Counters>,
) -> SnodraMessagingBuilder {
    let emitter = builder.emitter();
    let answered = Arc::new(AtomicI64::new(0));
    let (inventory_service, inventory_instance) = (service.to_string(), instance.to_string());
    let (rows_service, rows_instance) = (service.to_string(), instance.to_string());
    let (open_service, open_instance) = (service.to_string(), instance.to_string());
    let counters = Arc::clone(counters);
    builder
        .shared_query_handler::<Inventory, _, _>(move |q, _ctx| {
            let level = InventoryLevel {
                service: inventory_service.clone(),
                instance: inventory_instance.clone(),
                item: q.item,
                count: INVENTORY_COUNT,
                answered: answered.fetch_add(1, Ordering::Relaxed) + 1,
            };
            async move { Ok(level) }
        })
        .shared_streaming_query_handler::<Rows, _, _, _>(move |q, _ctx| {
            let stream = rows(&rows_service, &rows_instance, q.count, q.fail_at);
            async move { Ok(stream) }
        })
        .shared_subscription_query_handler::<WatchCounter, _, _>(move |q, _ctx| {
            let counter = counters.current(&q.name);
            async move { Ok(counter) }
        })
        .shared_query_handler::<OpenSubscriptions, _, _>(move |_q, _ctx| {
            let count = SubscriptionCount {
                service: open_service.clone(),
                instance: open_instance.clone(),
                open: i64::try_from(emitter.open_subscriptions()).unwrap_or(i64::MAX),
            };
            async move { Ok(count) }
        })
}

/// Adds one to this instance's counter `name` and emits the change to every subscription of that name it serves.
pub fn increment(counters: &Counters, emitter: &QueryUpdateEmitter, name: &str) -> Counter {
    counters.increment(name, |changed| {
        emitter.emit::<WatchCounter>(|q| q.name == changed.name, changed)
    })
}

pub fn routes() -> Router<AppState> {
    Router::new()
        .route("/inventory", get(inventory))
        .route("/scatter/inventory", get(scatter_inventory))
        .route("/stream/rows", get(stream_rows))
        .route("/subscribe/counter", get(subscribe_counter))
        .route("/counters/{name}/increment", post(increment_counter))
        .route("/subscribe/open", get(subscribe_open))
}

async fn inventory(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<InventoryLevel>, ApiError> {
    let item = params.text("item", Some("widget"))?;
    let level = state
        .app
        .queries()
        .send(&Inventory { item }, SendOptions::default())
        .await?;
    Ok(Json(level))
}

/// A failed part of a gather: the hub error code name and its message.
#[derive(Serialize, Debug, PartialEq, Eq)]
pub struct PartError {
    pub code: &'static str,
    pub message: String,
}

/// One part of a scatter-gather (`GET /scatter/inventory`, `GET /scatter/order-facts`): what the hub says about the
/// target, then its result or its error.
#[derive(Serialize, Debug, PartialEq, Eq)]
pub struct Part<R> {
    pub service: String,
    pub instance: String,
    pub result: Option<R>,
    pub error: Option<PartError>,
}

impl<R> From<ScatterPart<R>> for Part<R> {
    fn from(part: ScatterPart<R>) -> Part<R> {
        let (result, error) = match part.outcome {
            Ok(result) => (Some(result), None),
            Err(e) => (
                None,
                Some(PartError {
                    code: e.code.as_str_name(),
                    message: e.message,
                }),
            ),
        };
        Part {
            service: part.service,
            instance: part.instance,
            result,
            error,
        }
    }
}

/// The answer of a scatter-gather: the parts in arrival order, the failed ones, the targets the deadline left out.
#[derive(Serialize, Debug, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct Gather<R> {
    pub parts: Vec<Part<R>>,
    pub failed: u32,
    pub timed_out: u32,
}

pub type InventoryGather = Gather<InventoryLevel>;

/// `query` as a scatter-gather to every live instance of every service that serves it, within [`GATHER_DEADLINE`],
/// ending early after `max_results` successful parts when that is above 0. No target at all: 503 `NO_HANDLER`.
pub async fn gather<Q: Query>(
    state: &AppState,
    query: &Q,
    max_results: u32,
) -> Result<Gather<Q::Reply>, ApiError> {
    let options = ScatterOptions {
        timeout: Some(GATHER_DEADLINE),
        max_results,
        priority: None,
        retry: None,
    };
    let result = state.app.queries().scatter_gather(query, options).await?;
    Ok(Gather {
        parts: result.parts.into_iter().map(Part::from).collect(),
        failed: result.failed,
        timed_out: result.timed_out,
    })
}

async fn scatter_inventory(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<InventoryGather>, ApiError> {
    let item = params.text("item", Some("widget"))?;
    let max_results = fits("maxResults", params.int("maxResults", 0, 0)?)?;
    Ok(Json(scatter(&state, item, max_results).await?))
}

/// `examples.Inventory` for `item` as a scatter-gather: `GET /scatter/inventory`, and the built-in schedule.
pub async fn scatter(
    state: &AppState,
    item: String,
    max_results: u32,
) -> Result<InventoryGather, ApiError> {
    gather(state, &Inventory { item }, max_results).await
}

/// `GET /stream/rows`'s answer: the rows in arrival order, their number, and the service of the first row.
#[derive(Serialize, Debug, PartialEq, Eq)]
pub struct RowsResult {
    pub rows: Vec<Row>,
    pub count: usize,
    pub service: Option<String>,
}

async fn stream_rows(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<RowsResult>, ApiError> {
    let count = fits("count", params.int("count", 10, 0)?)?;
    let credit = fits("credit", params.int("credit", 64, 1)?)?;
    let max_results = fits("maxResults", params.int("maxResults", 0, 0)?)?;
    let take: usize = fits("take", params.int("take", 0, 0)?)?;
    let fail_at = fits("failAt", params.int("failAt", 0, 0)?)?;
    let request = RowsRequest {
        count,
        credit,
        max_results,
        take,
        fail_at,
    };
    Ok(Json(collect_rows(&state, request).await?))
}

/// What `GET /stream/rows` asks for (its parameters, read).
pub struct RowsRequest {
    pub count: i32,
    pub credit: u32,
    pub max_results: u32,
    pub take: usize,
    pub fail_at: i32,
}

/// Streams `examples.Rows` from one instance and collects it: `GET /stream/rows`, and the built-in schedule.
pub async fn collect_rows(state: &AppState, request: RowsRequest) -> Result<RowsResult, ApiError> {
    let RowsRequest {
        count,
        credit,
        max_results,
        take,
        fail_at,
    } = request;
    let options = StreamOptions {
        timeout: Some(STREAM_IDLE_TIMEOUT),
        max_results,
        priority: None,
        initial_credit: credit,
        retry: None,
    };
    let mut stream = state
        .app
        .queries()
        .stream(&Rows { count, fail_at }, options)
        .await?;
    let mut rows = Vec::new();
    while take == 0 || rows.len() < take {
        match stream.next().await {
            Some(Ok(row)) => rows.push(row),
            Some(Err(e)) => return Err(e.into()),
            None => break,
        }
    }
    // Dropping the stream before its end cancels it at the hub (`take`).
    drop(stream);
    let service = rows.first().map(|row| row.service.clone());
    Ok(RowsResult {
        count: rows.len(),
        rows,
        service,
    })
}

/// The answer of a watch (`GET /subscribe/counter`, `GET /stock/{sku}/watch`): the initial result, the updates that
/// arrived, and whether all those asked for did.
#[derive(Serialize, Debug, PartialEq, Eq)]
pub struct Watch<I, U> {
    pub initial: I,
    pub updates: Vec<U>,
    pub complete: bool,
}

/// `GET /subscribe/counter`'s answer.
pub type CounterWatch = Watch<Counter, CounterChanged>;

/// Subscribes to the counter `name`, collects the initial result and up to `updates` updates, and cancels the
/// subscription in every case. `timeoutMs` bounds the initial result and, separately, the wait for the updates.
async fn subscribe_counter(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<CounterWatch>, ApiError> {
    let name = params.text("name", None)?;
    let wanted: usize = fits("updates", params.int("updates", 1, 0)?)?;
    let timeout_ms: u64 = fits("timeoutMs", params.int("timeoutMs", 10_000, 1)?)?;
    let timeout = Duration::from_millis(timeout_ms);
    Ok(Json(
        watch_counter(&state, name, wanted, timeout, || {}).await?,
    ))
}

/// Subscribes to the counter `name`, calls `opened` once the initial result is in (the subscription is open), collects
/// up to `wanted` updates within `timeout`, and cancels the subscription in every case: `GET /subscribe/counter`, and
/// the built-in schedule.
pub async fn watch_counter(
    state: &AppState,
    name: String,
    wanted: usize,
    timeout: Duration,
    opened: impl FnOnce(),
) -> Result<CounterWatch, ApiError> {
    watch(state, &WatchCounter { name }, wanted, timeout, opened).await
}

/// Subscribes to `query`, calls `opened` once the initial result is in (the subscription is open), collects up to
/// `wanted` updates within `timeout`, and cancels the subscription in every case. `timeout` also bounds the initial
/// result.
pub async fn watch<Q: SubscriptionQuery>(
    state: &AppState,
    query: &Q,
    wanted: usize,
    timeout: Duration,
    opened: impl FnOnce(),
) -> Result<Watch<Q::Initial, Q::Update>, ApiError> {
    let options = SubscriptionOptions {
        timeout: Some(timeout),
        ..SubscriptionOptions::default()
    };
    let subscription = state.app.queries().subscribe(query, options).await?;
    let initial = subscription.initial;
    let mut stream = subscription.updates;
    opened();
    let mut updates = Vec::new();
    let mut failure = None;
    if wanted > 0 {
        let collect = async {
            while updates.len() < wanted {
                match stream.next().await {
                    Some(Ok(update)) => updates.push(update),
                    Some(Err(e)) => {
                        failure = Some(e);
                        break;
                    }
                    None => break,
                }
            }
        };
        // Ran out of time: `complete` is false below.
        let _ = tokio::time::timeout(timeout, collect).await;
    }
    // Dropping the updates cancels the subscription at the hub.
    drop(stream);
    if let Some(e) = failure {
        return Err(e.into());
    }
    let complete = updates.len() == wanted;
    Ok(Watch {
        initial,
        updates,
        complete,
    })
}

async fn increment_counter(
    State(state): State<AppState>,
    Path(name): Path<String>,
) -> Result<Json<Counter>, ApiError> {
    if name.trim().is_empty() {
        return Err(ApiError::bad_request("name must not be blank"));
    }
    Ok(Json(increment(
        &state.counters,
        &state.app.emitter(),
        &name,
    )))
}

/// The subscriptions every instance serves now: one `SubscriptionCount` per instance that answered in time.
async fn subscribe_open(
    State(state): State<AppState>,
) -> Result<Json<Vec<SubscriptionCount>>, ApiError> {
    let options = ScatterOptions {
        timeout: Some(GATHER_DEADLINE),
        ..ScatterOptions::default()
    };
    let query = OpenSubscriptions {
        scope: "all".to_string(),
    };
    let result = state.app.queries().scatter_gather(&query, options).await?;
    Ok(Json(
        result
            .parts
            .into_iter()
            .filter_map(|part| part.outcome.ok())
            .collect(),
    ))
}

#[cfg(test)]
mod tests {
    use futures::StreamExt;
    use snodra_messaging::MessagingError;
    use snodra_messaging::hub::{RemoteError, ScatterPart};
    use snodra_messaging::proto::ErrorCode;

    use super::{Counters, Part, rows};
    use crate::messages::InventoryLevel;

    fn collected(count: i32, fail_at: i32) -> Vec<Result<i32, String>> {
        futures::executor::block_on(
            rows("example-b", "b1", count, fail_at)
                .map(|r| r.map(|row| row.n).map_err(|e| e.to_string()))
                .collect(),
        )
    }

    #[test]
    fn rows_streams_one_to_count_naming_the_service_and_instance() {
        let first = futures::executor::block_on(rows("example-b", "b1", 3, 0).next())
            .unwrap()
            .unwrap();
        assert_eq!(
            (first.service.as_str(), first.instance.as_str(), first.n),
            ("example-b", "b1", 1)
        );
        assert_eq!(collected(3, 0), vec![Ok(1), Ok(2), Ok(3)]);
        assert_eq!(collected(0, 0), vec![]);
    }

    #[test]
    fn fail_at_ends_the_stream_with_a_handler_error_after_the_rows_before_it() {
        assert_eq!(
            collected(10, 3),
            vec![Ok(1), Ok(2), Err("Rows failed at row 3".to_string())]
        );
        let error = futures::executor::block_on(rows("example-b", "b1", 1, 1).next())
            .unwrap()
            .unwrap_err();
        assert!(
            matches!(error, MessagingError::RemoteHandler { .. }),
            "{error:?}"
        );
        assert_eq!(
            collected(i32::MAX, 1),
            vec![Err("Rows failed at row 1".to_string())]
        );
    }

    #[test]
    fn a_counter_starts_at_zero_and_notifies_its_increments_in_order() {
        let counters = Counters::new("example-b", "b1");
        assert_eq!(counters.current("fresh").value, 0);
        let mut seen = Vec::new();
        counters.increment("a", |c| seen.push(c.value));
        counters.increment("a", |c| seen.push(c.value));
        let b = counters.increment("b", |_| {});
        assert_eq!(seen, [1, 2]);
        assert_eq!(
            (b.service.as_str(), b.instance.as_str(), b.value),
            ("example-b", "b1", 1)
        );
        assert_eq!(counters.current("a").value, 2);
    }

    #[test]
    fn a_scatter_part_has_a_result_or_an_error_with_the_hub_code_name() {
        let level = InventoryLevel {
            service: "example-b".into(),
            instance: "b1".into(),
            item: "widget".into(),
            count: 3,
            answered: 1,
        };
        let ok = serde_json::to_value(Part::from(ScatterPart {
            service: "example-b".into(),
            instance: "id-1".into(),
            outcome: Ok(level),
        }))
        .unwrap();
        assert_eq!(ok["error"], serde_json::Value::Null);
        assert_eq!(ok["result"]["count"], 3);
        let failed = serde_json::to_value(Part::from(ScatterPart::<InventoryLevel> {
            service: "example-c".into(),
            instance: "id-2".into(),
            outcome: Err(RemoteError {
                code: ErrorCode::HandlerDisconnected,
                message: "gone".into(),
                details: vec![],
            }),
        }))
        .unwrap();
        assert_eq!(failed["result"], serde_json::Value::Null);
        assert_eq!(
            failed["error"],
            serde_json::json!({"code": "HANDLER_DISCONNECTED", "message": "gone"})
        );
    }
}
