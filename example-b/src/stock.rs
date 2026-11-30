//! The stock (contracts/messages.md, "Stock (example-b)"; contracts/http.md, "The story"): example-b keeps, per SKU,
//! its level, the units reserved, the status of its restock and the id of its current restock, and per order one
//! reservation. The state is in memory and per instance, lost on restart.
//!
//! - **Commands**: `stock.ReserveStock` (publishes `stock.StockReserved` and, when the level goes low while no restock
//!   is ordered, `stock.StockLow`, which starts the restock saga, `restock.rs`; out of stock, the handler fails),
//!   `stock.ReleaseStock` (publishes `stock.StockReleased`), `stock.Restock` (publishes `stock.StockRestocked`).
//! - **Queries**: `stock.GetStockLevel`, `stock.ListStock` (streaming), `stock.WatchStockLevel` (a subscription: an
//!   update each time an SKU's level or restock status changes, emitted while the state is locked, so in order).
//! - **HTTP**: `POST /stock/{sku}/reserve|release|restock`, `GET /stock/{sku}`, `GET /stock`, `GET /stock/{sku}/watch`,
//!   each through a `call_…` function the built-in schedule can call too. Every command goes through the library's
//!   sender, which answers it in-process (this instance handles it).
//!
//! The facts of `examples.OrderFacts` (`facts.rs`) are the story events this instance published for an order, kept
//! here as they are made.

use std::collections::HashMap;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;

use axum::body::Bytes;
use axum::extract::{Path, State};
use axum::routing::{get, post};
use axum::{Json, Router};
use futures::StreamExt;
use serde::{Deserialize, Serialize};
use snodra_messaging::{
    MessagingError, QueryUpdateEmitter, SendOptions, SnodraMessagingBuilder, StreamOptions,
};

use crate::http::{ApiError, AppState, Params, fits};
use crate::messages::now;
use crate::shared::{self, STREAM_IDLE_TIMEOUT, Watch};
use crate::story_messages::{
    Fact, GetStockLevel, ListStock, ReleaseStock, ReserveStock, Restock, StockLevel, StockLow,
    StockRelease, StockReleased, StockReservation, StockReserved, StockRestocked, WatchStockLevel,
};

/// The level of an SKU the instance has not touched; 0 for an SKU that starts with [`OUT_PREFIX`].
pub const INITIAL_STOCK: i64 = 100;
/// The prefix of an SKU with no stock.
pub const OUT_PREFIX: &str = "out-";
/// A reservation that leaves the level at this or less asks for a restock.
pub const LOW_LEVEL: i64 = 20;
/// What a delivered restock adds.
pub const RESTOCK_QUANTITY: i64 = 100;

pub const NONE: &str = "NONE";
pub const ORDERED: &str = "ORDERED";
pub const DELIVERED: &str = "DELIVERED";
pub const FAILED: &str = "FAILED";

const RESERVED: &str = "RESERVED";
const RELEASED: &str = "RELEASED";
const COMMITTED: &str = "COMMITTED";
const UNKNOWN: &str = "UNKNOWN";

/// One SKU: its [`StockLevel`] and the id of its current restock (`""` until the first `stock.StockLow`).
#[derive(Clone)]
struct Sku {
    level: StockLevel,
    restock_id: String,
}

fn initial(sku: &str) -> StockLevel {
    StockLevel {
        sku: sku.to_string(),
        level: if sku.starts_with(OUT_PREFIX) {
            0
        } else {
            INITIAL_STOCK
        },
        reserved: 0,
        restock_status: NONE.to_string(),
        restock_reason: String::new(),
    }
}

/// The reservation of one order: its SKU, quantity, status and the reply it was first given.
struct Reservation {
    sku: String,
    quantity: i64,
    status: &'static str,
    reply: StockReservation,
}

#[derive(Default)]
struct Inner {
    skus: HashMap<String, Sku>,
    /// The SKUs in the order they were first touched.
    touched: Vec<String>,
    reservations: HashMap<String, Reservation>,
    /// Per order, the story events published for it, oldest first.
    facts: HashMap<String, Vec<Fact>>,
}

impl Inner {
    /// The SKU, touching it (it starts at its initial level).
    fn touch(&mut self, sku: &str) -> &mut Sku {
        if !self.skus.contains_key(sku) {
            self.touched.push(sku.to_string());
        }
        self.skus.entry(sku.to_string()).or_insert_with(|| Sku {
            level: initial(sku),
            restock_id: String::new(),
        })
    }

    fn fact(&mut self, order_id: &str, type_name: &str, at: &str) {
        self.facts
            .entry(order_id.to_string())
            .or_default()
            .push(Fact {
                type_name: type_name.to_string(),
                at: at.to_string(),
            });
    }
}

/// What a reservation did: the reply, the `stock.StockReserved` to publish (`None` for a repeat), and the
/// `stock.StockLow` to publish after it when the level went low.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Reserved {
    pub reply: StockReservation,
    pub reserved: Option<StockReserved>,
    pub low: Option<StockLow>,
}

/// A reservation refused: `quantity` is above the SKU's `level`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OutOfStock {
    pub sku: String,
    pub quantity: i64,
    pub level: i64,
}

impl From<OutOfStock> for MessagingError {
    /// The handler's failure: a caller sees `HANDLER_ERROR`, a saga `SagaCommandFailed` with `FAILED`.
    fn from(e: OutOfStock) -> MessagingError {
        MessagingError::RemoteHandler {
            type_name: "stock.ReserveStock".to_string(),
            message: format!(
                "OUT_OF_STOCK: {} of {} asked, {} in stock",
                e.quantity, e.sku, e.level
            ),
            details: Vec::new(),
        }
    }
}

/// The stock of this instance; cheap to clone. With an emitter, every change of an SKU's level or restock status is
/// emitted to the `stock.WatchStockLevel` subscriptions of that SKU this instance serves.
#[derive(Clone, Default)]
pub struct Stock {
    inner: Arc<Mutex<Inner>>,
    emitter: Option<QueryUpdateEmitter>,
}

impl Stock {
    pub fn with_emitter(emitter: QueryUpdateEmitter) -> Stock {
        Stock {
            inner: Arc::default(),
            emitter: Some(emitter),
        }
    }

    fn lock(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|p| p.into_inner())
    }

    /// Emits `after` when its level or restock status differs from `before` (called with the state locked).
    fn changed(&self, before: &StockLevel, after: &StockLevel) {
        if before.level == after.level && before.restock_status == after.restock_status {
            return;
        }
        if let Some(emitter) = &self.emitter {
            emitter.emit::<WatchStockLevel>(|q| q.sku == after.sku, after);
        }
    }

    /// Reserves `quantity` of `sku` for `order_id` (contracts/messages.md, `stock.ReserveStock`). An order that
    /// already has a reservation gets the reply it was first given, and nothing changes.
    pub fn reserve(
        &self,
        order_id: &str,
        sku: &str,
        quantity: i64,
    ) -> Result<Reserved, OutOfStock> {
        let mut inner = self.lock();
        if let Some(existing) = inner.reservations.get(order_id) {
            return Ok(Reserved {
                reply: existing.reply.clone(),
                reserved: None,
                low: None,
            });
        }
        let entry = inner.touch(sku);
        let before = entry.level.clone();
        if quantity > entry.level.level {
            return Err(OutOfStock {
                sku: sku.to_string(),
                quantity,
                level: entry.level.level,
            });
        }
        entry.level.level -= quantity;
        entry.level.reserved = entry.level.reserved.saturating_add(quantity);
        let level = entry.level.level;
        let at = now();
        let low = (level <= LOW_LEVEL && entry.level.restock_status != ORDERED).then(|| {
            let restock_id = uuid::Uuid::new_v4().to_string();
            entry.restock_id = restock_id.clone();
            entry.level.restock_status = ORDERED.to_string();
            entry.level.restock_reason = String::new();
            StockLow {
                sku: sku.to_string(),
                level,
                restock_id,
                at: at.clone(),
            }
        });
        let after = entry.level.clone();
        let reply = StockReservation {
            order_id: order_id.to_string(),
            sku: sku.to_string(),
            quantity,
            level,
        };
        let reserved = StockReserved {
            order_id: order_id.to_string(),
            sku: sku.to_string(),
            quantity,
            level,
            at,
        };
        inner.reservations.insert(
            order_id.to_string(),
            Reservation {
                sku: sku.to_string(),
                quantity,
                status: RESERVED,
                reply: reply.clone(),
            },
        );
        inner.fact(order_id, "stock.StockReserved", &reserved.at);
        self.changed(&before, &after);
        Ok(Reserved {
            reply,
            reserved: Some(reserved),
            low,
        })
    }

    /// Releases the reservation of `order_id` when it is `RESERVED`: the `stock.StockReleased` to publish, `None` when
    /// there was nothing to release.
    pub fn release(&self, order_id: &str) -> Option<StockReleased> {
        let mut inner = self.lock();
        let reservation = inner
            .reservations
            .get_mut(order_id)
            .filter(|r| r.status == RESERVED)?;
        reservation.status = RELEASED;
        let (sku, quantity) = (reservation.sku.clone(), reservation.quantity);
        let entry = inner.touch(&sku);
        let before = entry.level.clone();
        entry.level.level = entry.level.level.saturating_add(quantity);
        entry.level.reserved -= quantity;
        let after = entry.level.clone();
        let released = StockReleased {
            order_id: order_id.to_string(),
            sku,
            quantity,
            level: after.level,
            at: now(),
        };
        inner.fact(order_id, "stock.StockReleased", &released.at);
        self.changed(&before, &after);
        Some(released)
    }

    /// The reservation of `order_id`, when `RESERVED`, becomes `COMMITTED`: its units leave `reserved`.
    pub fn commit(&self, order_id: &str) {
        let mut inner = self.lock();
        let Some(reservation) = inner
            .reservations
            .get_mut(order_id)
            .filter(|r| r.status == RESERVED)
        else {
            return;
        };
        reservation.status = COMMITTED;
        let (sku, quantity) = (reservation.sku.clone(), reservation.quantity);
        let entry = inner.touch(&sku);
        entry.level.reserved -= quantity;
    }

    /// Adds `quantity` to the level of `sku`; a restock `ORDERED` becomes `DELIVERED`. The SKU after it.
    pub fn restock(&self, sku: &str, quantity: i64) -> StockLevel {
        let mut inner = self.lock();
        let entry = inner.touch(sku);
        let before = entry.level.clone();
        entry.level.level = entry.level.level.saturating_add(quantity);
        if entry.level.restock_status == ORDERED {
            entry.level.restock_status = DELIVERED.to_string();
            entry.level.restock_reason = String::new();
        }
        let after = entry.level.clone();
        self.changed(&before, &after);
        after
    }

    /// The restock `restock_id` of `sku` failed with `reason` (contracts/messages.md, "Failing a restock"): only while
    /// it is the SKU's current restock and that is `ORDERED` does the SKU become `FAILED` with that reason. Whether the
    /// saga publishes `stock.RestockFailed`: `true` also when this restock already failed the SKU (the saga's handler
    /// run again), so a repeat publishes what the first run would have.
    pub fn restock_failed(&self, sku: &str, restock_id: &str, reason: &str) -> bool {
        let mut inner = self.lock();
        let Some(entry) = inner.skus.get_mut(sku) else {
            return false;
        };
        let current = !restock_id.is_empty() && entry.restock_id == restock_id;
        if !current {
            return false;
        }
        if entry.level.restock_status == FAILED {
            return true;
        }
        if entry.level.restock_status != ORDERED {
            return false;
        }
        let before = entry.level.clone();
        entry.level.restock_status = FAILED.to_string();
        entry.level.restock_reason = reason.to_string();
        let after = entry.level.clone();
        self.changed(&before, &after);
        true
    }

    /// The SKU as it is now, its initial level when never touched (a read does not touch it).
    pub fn level(&self, sku: &str) -> StockLevel {
        self.lock()
            .skus
            .get(sku)
            .map(|entry| entry.level.clone())
            .unwrap_or_else(|| initial(sku))
    }

    /// The SKUs touched whose name starts with `prefix`, in the order first touched.
    pub fn list(&self, prefix: &str) -> Vec<StockLevel> {
        let inner = self.lock();
        inner
            .touched
            .iter()
            .filter(|sku| sku.starts_with(prefix))
            .filter_map(|sku| inner.skus.get(sku).map(|entry| entry.level.clone()))
            .collect()
    }

    /// What this instance knows of the order: the status of its reservation (`UNKNOWN` when none) and the story events
    /// it published for it, oldest first.
    pub fn facts(&self, order_id: &str) -> (String, Vec<Fact>) {
        let inner = self.lock();
        let status = inner
            .reservations
            .get(order_id)
            .map_or(UNKNOWN, |r| r.status);
        let facts = inner.facts.get(order_id).cloned().unwrap_or_default();
        (status.to_string(), facts)
    }
}

/// A command's `quantity` below 1 is no request this service can handle (`INVALID_REQUEST` to a caller).
fn at_least_one(quantity: i64) -> Result<(), MessagingError> {
    if quantity < 1 {
        return Err(MessagingError::InvalidMessage(format!(
            "quantity must be at least 1, got {quantity}"
        )));
    }
    Ok(())
}

/// The stock's command and query handlers on `builder`.
pub fn register(builder: SnodraMessagingBuilder, stock: &Stock) -> SnodraMessagingBuilder {
    let events = builder.events();
    let (reserving, releasing, restocking) = (stock.clone(), stock.clone(), stock.clone());
    let (reading, listing, watching) = (stock.clone(), stock.clone(), stock.clone());
    let (reserve_events, release_events, restock_events) = (events.clone(), events.clone(), events);
    builder
        .command::<ReserveStock, _, _>(move |cmd, _ctx| {
            let (stock, events) = (reserving.clone(), reserve_events.clone());
            async move {
                at_least_one(cmd.quantity)?;
                let reserved = stock.reserve(&cmd.order_id, &cmd.sku, cmd.quantity)?;
                if let Some(event) = &reserved.reserved {
                    events.publish(event, Some(&event.order_id)).await?;
                }
                if let Some(low) = &reserved.low {
                    events.publish(low, Some(&low.sku)).await?;
                    tracing::info!(
                        "{} is low ({}): restock {}",
                        low.sku,
                        low.level,
                        low.restock_id
                    );
                }
                Ok(reserved.reply)
            }
        })
        .command::<ReleaseStock, _, _>(move |cmd, _ctx| {
            let (stock, events) = (releasing.clone(), release_events.clone());
            async move {
                let released = match stock.release(&cmd.order_id) {
                    Some(event) => {
                        events.publish(&event, Some(&event.order_id)).await?;
                        true
                    }
                    None => false,
                };
                Ok(StockRelease {
                    order_id: cmd.order_id,
                    released,
                })
            }
        })
        .command::<Restock, _, _>(move |cmd, _ctx| {
            let (stock, events) = (restocking.clone(), restock_events.clone());
            async move {
                at_least_one(cmd.quantity)?;
                let level = stock.restock(&cmd.sku, cmd.quantity);
                let restocked = StockRestocked {
                    sku: cmd.sku.clone(),
                    quantity: cmd.quantity,
                    level: level.level,
                    at: now(),
                };
                events.publish(&restocked, Some(&restocked.sku)).await?;
                Ok(level)
            }
        })
        .query::<GetStockLevel, _, _>(move |q, _ctx| {
            let level = reading.level(&q.sku);
            async move { Ok(level) }
        })
        .streaming_query::<ListStock, _, _, _>(move |q, _ctx| {
            let items = listing.list(&q.prefix);
            async move { Ok(futures::stream::iter(items.into_iter().map(Ok))) }
        })
        .subscription_query::<WatchStockLevel, _, _>(move |q, _ctx| {
            let level = watching.level(&q.sku);
            async move { Ok(level) }
        })
}

pub fn routes() -> Router<AppState> {
    Router::new()
        .route("/stock", get(list))
        .route("/stock/{sku}", get(get_level))
        .route("/stock/{sku}/reserve", post(reserve))
        .route("/stock/{sku}/release", post(release))
        .route("/stock/{sku}/restock", post(restock))
        .route("/stock/{sku}/watch", get(watch))
}

/// The routing key of a command: the order's id, else the id it has (contracts/http.md, "Routing keys").
fn keyed(key: &str) -> SendOptions {
    SendOptions {
        routing_key: Some(key.to_string()),
        ..SendOptions::default()
    }
}

/// The SKU of the path: not blank.
fn sku_of(sku: &str) -> Result<String, ApiError> {
    if sku.trim().is_empty() {
        return Err(ApiError::bad_request("sku must not be blank"));
    }
    Ok(sku.to_string())
}

/// A request body of the endpoint's fields, each of the JSON type the endpoint names (a string given as a number, a
/// number given as a string or with a fraction, a missing field: 400).
fn body<T: serde::de::DeserializeOwned>(body: &[u8]) -> Result<T, ApiError> {
    serde_json::from_slice(body).map_err(|e| ApiError::bad_request(format!("the body: {e}")))
}

fn not_blank(name: &str, value: String) -> Result<String, ApiError> {
    if value.trim().is_empty() {
        return Err(ApiError::bad_request(format!("{name} must not be blank")));
    }
    Ok(value)
}

fn positive(name: &str, value: i64) -> Result<i64, ApiError> {
    if value < 1 {
        return Err(ApiError::bad_request(format!("{name} must be at least 1")));
    }
    Ok(value)
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ReserveBody {
    order_id: String,
    quantity: i64,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ReleaseBody {
    order_id: String,
}

#[derive(Deserialize)]
struct RestockBody {
    quantity: i64,
}

async fn reserve(
    State(state): State<AppState>,
    Path(sku): Path<String>,
    raw: Bytes,
) -> Result<Json<StockReservation>, ApiError> {
    let sku = sku_of(&sku)?;
    let request: ReserveBody = body(&raw)?;
    let order_id = not_blank("orderId", request.order_id)?;
    let quantity = positive("quantity", request.quantity)?;
    Ok(Json(call_reserve(&state, sku, order_id, quantity).await?))
}

/// Sends `stock.ReserveStock`, keyed by the order: `POST /stock/{sku}/reserve`, and the built-in schedule. Out of stock
/// is the handler's failure, a 502 `HANDLER_ERROR`.
pub async fn call_reserve(
    state: &AppState,
    sku: String,
    order_id: String,
    quantity: i64,
) -> Result<StockReservation, ApiError> {
    let options = keyed(&order_id);
    let command = ReserveStock {
        order_id,
        sku,
        quantity,
    };
    Ok(state.app.commands().send_command(&command, options).await?)
}

async fn release(
    State(state): State<AppState>,
    Path(sku): Path<String>,
    raw: Bytes,
) -> Result<Json<StockRelease>, ApiError> {
    sku_of(&sku)?;
    let request: ReleaseBody = body(&raw)?;
    let order_id = not_blank("orderId", request.order_id)?;
    Ok(Json(call_release(&state, order_id).await?))
}

/// Sends `stock.ReleaseStock`, keyed by the order (the path's SKU is not sent).
pub async fn call_release(state: &AppState, order_id: String) -> Result<StockRelease, ApiError> {
    let options = keyed(&order_id);
    let command = ReleaseStock { order_id };
    Ok(state.app.commands().send_command(&command, options).await?)
}

async fn restock(
    State(state): State<AppState>,
    Path(sku): Path<String>,
    raw: Bytes,
) -> Result<Json<StockLevel>, ApiError> {
    let sku = sku_of(&sku)?;
    let request: RestockBody = body(&raw)?;
    let quantity = positive("quantity", request.quantity)?;
    Ok(Json(call_restock(&state, sku, quantity).await?))
}

/// Sends `stock.Restock`, keyed by the SKU.
pub async fn call_restock(
    state: &AppState,
    sku: String,
    quantity: i64,
) -> Result<StockLevel, ApiError> {
    let options = keyed(&sku);
    let command = Restock { sku, quantity };
    Ok(state.app.commands().send_command(&command, options).await?)
}

async fn get_level(
    State(state): State<AppState>,
    Path(sku): Path<String>,
) -> Result<Json<StockLevel>, ApiError> {
    let sku = sku_of(&sku)?;
    Ok(Json(call_level(&state, sku).await?))
}

/// Sends `stock.GetStockLevel`: never a 404 (an SKU never touched answers its initial level).
pub async fn call_level(state: &AppState, sku: String) -> Result<StockLevel, ApiError> {
    let options = keyed(&sku);
    Ok(state
        .app
        .queries()
        .send_query(&GetStockLevel { sku }, options)
        .await?)
}

/// `GET /stock`'s answer: the items in the order they arrived, and their number.
#[derive(Serialize, Debug, PartialEq, Eq)]
pub struct Items<T> {
    pub items: Vec<T>,
    pub count: usize,
}

async fn list(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<Items<StockLevel>>, ApiError> {
    let prefix = params.0.get("prefix").cloned().unwrap_or_default();
    let take: usize = fits("take", params.int("take", 0, 0)?)?;
    let credit: u32 = fits("credit", params.int("credit", 64, 1)?)?;
    Ok(Json(call_list(&state, prefix, credit, take).await?))
}

/// Streams `stock.ListStock` and collects it; `take` above 0 stops after that many items and cancels the stream.
pub async fn call_list(
    state: &AppState,
    prefix: String,
    credit: u32,
    take: usize,
) -> Result<Items<StockLevel>, ApiError> {
    let options = StreamOptions {
        timeout: Some(STREAM_IDLE_TIMEOUT),
        max_results: 0,
        priority: None,
        initial_credit: credit,
    };
    let mut stream = state
        .app
        .queries()
        .stream(&ListStock { prefix }, options)
        .await?;
    let mut items = Vec::new();
    while take == 0 || items.len() < take {
        match stream.next().await {
            Some(Ok(item)) => items.push(item),
            Some(Err(e)) => return Err(e.into()),
            None => break,
        }
    }
    // Dropping the stream before its end cancels it at the hub (`take`).
    drop(stream);
    Ok(Items {
        count: items.len(),
        items,
    })
}

async fn watch(
    State(state): State<AppState>,
    Path(sku): Path<String>,
    params: Params,
) -> Result<Json<Watch<StockLevel, StockLevel>>, ApiError> {
    let sku = sku_of(&sku)?;
    let wanted: usize = fits("updates", params.int("updates", 1, 0)?)?;
    let timeout_ms: u64 = fits("timeoutMs", params.int("timeoutMs", 10_000, 1)?)?;
    Ok(Json(
        call_watch(&state, sku, wanted, Duration::from_millis(timeout_ms)).await?,
    ))
}

/// Subscribes to `stock.WatchStockLevel` of `sku`, collects the initial level and up to `wanted` updates within
/// `timeout`, and cancels the subscription, as `GET /subscribe/counter` does.
pub async fn call_watch(
    state: &AppState,
    sku: String,
    wanted: usize,
    timeout: Duration,
) -> Result<Watch<StockLevel, StockLevel>, ApiError> {
    shared::watch(state, &WatchStockLevel { sku }, wanted, timeout, || {}).await
}

#[cfg(test)]
mod tests {
    use super::Stock;

    fn level(stock: &Stock, sku: &str) -> (i64, i64, String) {
        let l = stock.level(sku);
        (l.level, l.reserved, l.restock_status)
    }

    #[test]
    fn a_fresh_sku_holds_100_and_an_out_sku_none() {
        let stock = Stock::default();
        assert_eq!(level(&stock, "mug"), (100, 0, "NONE".to_string()));
        assert_eq!(level(&stock, "out-mug"), (0, 0, "NONE".to_string()));
    }

    #[test]
    fn a_reservation_takes_the_level_down() {
        let stock = Stock::default();
        let reserved = stock.reserve("o1", "mug", 10).unwrap();
        assert_eq!(reserved.reply.level, 90);
        assert!(reserved.reserved.is_some(), "published");
        assert_eq!(level(&stock, "mug"), (90, 10, "NONE".to_string()));
    }

    #[test]
    fn the_same_order_reserved_again_takes_nothing() {
        let stock = Stock::default();
        let first = stock.reserve("o1", "mug", 10).unwrap();
        let again = stock.reserve("o1", "mug", 10).unwrap();
        assert_eq!(again.reply, first.reply);
        assert!(again.reserved.is_none(), "not published");
        assert!(again.low.is_none());
        assert_eq!(level(&stock, "mug"), (90, 10, "NONE".to_string()));
    }

    #[test]
    fn more_than_the_level_is_out_of_stock() {
        let stock = Stock::default();
        assert!(stock.reserve("o", "out-x", 1).is_err());
        assert!(stock.reserve("o2", "mug", 101).is_err());
        // Touched, unchanged, nothing recorded.
        assert_eq!(level(&stock, "mug"), (100, 0, "NONE".to_string()));
        assert_eq!(
            stock
                .list("")
                .iter()
                .map(|l| l.sku.as_str())
                .collect::<Vec<_>>(),
            ["out-x", "mug"]
        );
        assert_eq!(stock.facts("o").0, "UNKNOWN");
    }

    #[test]
    fn a_level_of_20_or_less_asks_for_a_restock_once() {
        let stock = Stock::default();
        let first = stock.reserve("o1", "mug", 85).unwrap();
        let low = first.low.expect("StockLow");
        assert_eq!((low.sku.as_str(), low.level), ("mug", 15));
        assert!(!low.restock_id.is_empty());
        assert_eq!(stock.level("mug").restock_status, "ORDERED");
        let second = stock.reserve("o2", "mug", 5).unwrap();
        assert!(second.low.is_none());
        assert_eq!(level(&stock, "mug"), (10, 90, "ORDERED".to_string()));
    }

    #[test]
    fn a_release_gives_back_once() {
        let stock = Stock::default();
        stock.reserve("o1", "mug", 10).unwrap();
        let released = stock.release("o1").expect("released");
        assert_eq!(
            (released.sku.as_str(), released.quantity, released.level),
            ("mug", 10, 100)
        );
        assert!(stock.release("o1").is_none());
        assert!(stock.release("nobody").is_none());
        assert_eq!(level(&stock, "mug"), (100, 0, "NONE".to_string()));
    }

    #[test]
    fn a_restock_adds_and_marks_delivered() {
        let stock = Stock::default();
        stock.reserve("o1", "mug", 85).unwrap();
        let after = stock.restock("mug", 100);
        assert_eq!(
            (after.level, after.reserved, after.restock_status.as_str()),
            (115, 85, "DELIVERED")
        );
        // A restock of an SKU never ordered adds and leaves its status.
        let fresh = stock.restock("cup", 5);
        assert_eq!((fresh.level, fresh.restock_status.as_str()), (105, "NONE"));
    }

    #[test]
    fn a_completed_order_is_committed() {
        let stock = Stock::default();
        stock.reserve("o1", "mug", 10).unwrap();
        stock.commit("o1");
        assert_eq!(level(&stock, "mug"), (90, 0, "NONE".to_string()));
        assert_eq!(stock.facts("o1").0, "COMMITTED");
        // A committed reservation is never released.
        assert!(stock.release("o1").is_none());
        assert_eq!(level(&stock, "mug"), (90, 0, "NONE".to_string()));
    }

    #[test]
    fn the_list_is_by_prefix_in_the_order_first_touched() {
        let stock = Stock::default();
        stock.restock("mug-b", 1);
        stock.reserve("o1", "cup-a", 1).unwrap();
        stock.reserve("o2", "mug-a", 1).unwrap();
        stock.restock("mug-b", 1);
        // A read does not touch.
        stock.level("mug-c");
        let skus = |prefix: &str| {
            stock
                .list(prefix)
                .into_iter()
                .map(|l| l.sku)
                .collect::<Vec<_>>()
        };
        assert_eq!(skus("mug-"), ["mug-b", "mug-a"]);
        assert_eq!(skus(""), ["mug-b", "cup-a", "mug-a"]);
        assert!(skus("none-").is_empty());
    }

    #[test]
    fn the_facts_of_an_order_are_what_was_published_for_it() {
        let stock = Stock::default();
        let reserved = stock.reserve("o1", "mug", 10).unwrap().reserved.unwrap();
        let types = |facts: Vec<super::Fact>| {
            facts
                .into_iter()
                .map(|f| (f.type_name, f.at))
                .collect::<Vec<_>>()
        };
        let (status, facts) = stock.facts("o1");
        assert_eq!(status, "RESERVED");
        assert_eq!(
            types(facts),
            [("stock.StockReserved".to_string(), reserved.at.clone())]
        );
        let released = stock.release("o1").unwrap();
        let (status, facts) = stock.facts("o1");
        assert_eq!(status, "RELEASED");
        assert_eq!(
            types(facts),
            [
                ("stock.StockReserved".to_string(), reserved.at),
                ("stock.StockReleased".to_string(), released.at),
            ]
        );
        assert_eq!(stock.facts("o-unknown"), ("UNKNOWN".to_string(), vec![]));
    }

    #[test]
    fn a_failed_restock_counts_only_for_the_current_ordered_restock() {
        let stock = Stock::default();
        let low = stock.reserve("o1", "mug", 85).unwrap().low.unwrap();
        assert!(!stock.restock_failed("mug", "another", "TIMEOUT"));
        assert!(stock.restock_failed("mug", &low.restock_id, "TIMEOUT"));
        let l = stock.level("mug");
        assert_eq!(
            (l.restock_status.as_str(), l.restock_reason.as_str()),
            ("FAILED", "TIMEOUT")
        );
        // The same failure again (a handler run again) still counts, and changes nothing.
        assert!(stock.restock_failed("mug", &low.restock_id, "TIMEOUT"));
        // Restocked by hand: DELIVERED, and the late failure counts no more.
        let other = Stock::default();
        let low = other.reserve("o1", "mug", 85).unwrap().low.unwrap();
        other.restock("mug", 5);
        assert!(!other.restock_failed("mug", &low.restock_id, "TIMEOUT"));
        assert_eq!(other.level("mug").restock_status, "DELIVERED");
    }
}
