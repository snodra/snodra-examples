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
//!   sender, which answers it in-process by default (this instance handles it), and through a hub when it sends
//!   everything through one, as in the sandbox (`SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB`).
//!
//! The facts of `examples.OrderFacts` (`facts.rs`) are the story events this instance published for an order, kept
//! here as they are made.
//!
//! A command changes the state under the lock and publishes outside it (the outbox is a database write). When the
//! publish fails, the change is taken back ([`Stock::unreserve`], [`Stock::unlow`], [`Stock::unrelease`],
//! [`Stock::unrestock`]: the fact always, the rest only while it is still what the command made) and the command fails
//! with the library's retryable marker (`MessagingError::RetryableExternal`): a saga's relay sends it again, and a
//! caller over HTTP gets the handler error. When only `stock.StockLow` fails, the reservation happened and its event is
//! out: the restock order alone is taken back, the failure is logged and `stock.ReserveStock` succeeds.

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
    /// The current restock once the restock saga has handled its supplier's delivery (`""` until one is; an older
    /// restock's delivery sets nothing): set before that handling commits, so a failure of the same restock handled
    /// beside it never sets `FAILED` ([`Stock::delivering`]).
    delivered_id: String,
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
            delivered_id: String::new(),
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
    /// What `low` replaced, to take the restock order back ([`Stock::unlow`]).
    replaced: Option<Restocking>,
}

/// An SKU's restock as it was before a `stock.StockLow` replaced it: its status, reason and id.
#[derive(Debug, Clone, PartialEq, Eq)]
struct Restocking {
    status: String,
    reason: String,
    restock_id: String,
}

/// What a restock did: the SKU after it, and whether it turned an `ORDERED` restock into `DELIVERED` (to take it back,
/// [`Stock::unrestock`]).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Restocked {
    pub level: StockLevel,
    delivered: bool,
}

/// A restock saga's outcome met another outcome of the same restock that has not committed yet: the handling fails.
/// The library attempts an event's handling twice in quick succession (a deadline's is left for its next claim), and
/// by then finds the saga as the first one left it; an event's handling that loses both attempts is parked as a saga
/// failure.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RestockRace(pub String);

impl From<RestockRace> for MessagingError {
    /// The saga handler's failure, which fails its handling.
    fn from(e: RestockRace) -> MessagingError {
        MessagingError::RemoteHandler {
            type_name: "stock.Restocking".to_string(),
            message: e.0,
            details: Vec::new(),
        }
    }
}

/// The failure of a command whose event `type_name` could not be published, its change taken back: retryable.
fn not_published(type_name: &str, e: &MessagingError) -> MessagingError {
    MessagingError::RetryableExternal(format!("{type_name} could not be published: {e}"))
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
                replaced: None,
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
        let mut replaced = None;
        let low = (level <= LOW_LEVEL && entry.level.restock_status != ORDERED).then(|| {
            replaced = Some(Restocking {
                status: entry.level.restock_status.clone(),
                reason: entry.level.restock_reason.clone(),
                restock_id: entry.restock_id.clone(),
            });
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
            replaced,
        })
    }

    /// Takes back the reservation `reserved` made for `order_id` when its `stock.StockReserved` could not be published:
    /// its fact goes; while it is still `RESERVED`, the reservation goes and its units come back; and its restock order,
    /// if it made one, is taken back ([`Stock::unlow`]).
    pub fn unreserve(&self, order_id: &str, reserved: &Reserved) {
        let Some(event) = &reserved.reserved else {
            return;
        };
        {
            let mut inner = self.lock();
            Self::drop_fact(&mut inner, order_id, "stock.StockReserved", &event.at);
            if inner
                .reservations
                .get(order_id)
                .is_some_and(|r| r.status == RESERVED)
            {
                inner.reservations.remove(order_id);
                let entry = inner.touch(&event.sku);
                let before = entry.level.clone();
                entry.level.level = entry.level.level.saturating_add(event.quantity);
                entry.level.reserved -= event.quantity;
                let after = entry.level.clone();
                self.changed(&before, &after);
            }
        }
        self.unlow(reserved);
    }

    /// Takes back the restock order a reservation made when its `stock.StockLow` could not be published: while the SKU's
    /// current restock is still that one and `ORDERED`, its status, reason and id are again what they were before, so
    /// a later reservation asks for a restock again.
    pub fn unlow(&self, reserved: &Reserved) {
        let (Some(low), Some(replaced)) = (&reserved.low, &reserved.replaced) else {
            return;
        };
        let mut inner = self.lock();
        let Some(entry) = inner.skus.get_mut(&low.sku) else {
            return;
        };
        if entry.restock_id != low.restock_id || entry.level.restock_status != ORDERED {
            return;
        }
        let before = entry.level.clone();
        entry.restock_id = replaced.restock_id.clone();
        entry.level.restock_status = replaced.status.clone();
        entry.level.restock_reason = replaced.reason.clone();
        let after = entry.level.clone();
        self.changed(&before, &after);
    }

    /// Removes the fact `type_name` at `at` of `order_id` (called with the state locked).
    fn drop_fact(inner: &mut Inner, order_id: &str, type_name: &str, at: &str) {
        if let Some(facts) = inner.facts.get_mut(order_id) {
            if let Some(i) = facts
                .iter()
                .rposition(|f| f.type_name == type_name && f.at == at)
            {
                facts.remove(i);
            }
            if facts.is_empty() {
                inner.facts.remove(order_id);
            }
        }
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

    /// Takes back the release `released` when its `stock.StockReleased` could not be published: its fact goes, and while
    /// the reservation is still `RELEASED` and the level still holds its units it is `RESERVED` again with them. A level
    /// never goes below 0: when the units were reserved by another order meanwhile, the release stands (without its
    /// event), and a repeat of the command finds nothing to release.
    pub fn unrelease(&self, released: &StockReleased) {
        let mut inner = self.lock();
        Self::drop_fact(
            &mut inner,
            &released.order_id,
            "stock.StockReleased",
            &released.at,
        );
        let still_released = inner
            .reservations
            .get(&released.order_id)
            .is_some_and(|r| r.status == RELEASED);
        let units_held = inner
            .skus
            .get(&released.sku)
            .is_some_and(|entry| entry.level.level >= released.quantity);
        if !still_released || !units_held {
            return;
        }
        if let Some(reservation) = inner.reservations.get_mut(&released.order_id) {
            reservation.status = RESERVED;
        }
        let entry = inner.touch(&released.sku);
        let before = entry.level.clone();
        entry.level.level -= released.quantity;
        entry.level.reserved = entry.level.reserved.saturating_add(released.quantity);
        let after = entry.level.clone();
        self.changed(&before, &after);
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

    /// Adds `quantity` to the level of `sku`; a restock `ORDERED` becomes `DELIVERED`.
    pub fn restock(&self, sku: &str, quantity: i64) -> Restocked {
        let mut inner = self.lock();
        let entry = inner.touch(sku);
        let before = entry.level.clone();
        entry.level.level = entry.level.level.saturating_add(quantity);
        let delivered = entry.level.restock_status == ORDERED;
        if delivered {
            entry.level.restock_status = DELIVERED.to_string();
            entry.level.restock_reason = String::new();
        }
        let after = entry.level.clone();
        self.changed(&before, &after);
        Restocked {
            level: after,
            delivered,
        }
    }

    /// Takes back the restock `restocked` of `quantity` when its `stock.StockRestocked` could not be published: while the
    /// level still holds `quantity`, it goes down by it, and a restock it made `DELIVERED` is `ORDERED` again while it is
    /// still `DELIVERED`. A level never goes below 0: when the units were reserved meanwhile, the restock stands (without
    /// its event), and a repeat of the command adds again, as every `stock.Restock` does.
    pub fn unrestock(&self, sku: &str, quantity: i64, restocked: &Restocked) {
        let mut inner = self.lock();
        let Some(entry) = inner.skus.get_mut(sku) else {
            return;
        };
        if entry.level.level < quantity {
            // Reserved meanwhile: a level never goes below 0, so the restock stands (without its event).
            return;
        }
        let before = entry.level.clone();
        entry.level.level -= quantity;
        if restocked.delivered && entry.level.restock_status == DELIVERED {
            entry.level.restock_status = ORDERED.to_string();
        }
        let after = entry.level.clone();
        self.changed(&before, &after);
    }

    /// The restock `restock_id` of `sku` failed with `reason` (contracts/messages.md, "Failing a restock"): only while
    /// it is the SKU's current restock and that is `ORDERED` does the SKU become `FAILED` with that reason. Whether the
    /// saga publishes `stock.RestockFailed`: `true` also when this restock already failed the SKU with the same reason
    /// (the saga's handler run again), so a repeat publishes what the first run would have. A failure with another
    /// reason, or a failure of a restock whose delivery was handled ([`Stock::delivering`]), meets an outcome of the
    /// same saga that has not committed yet: [`RestockRace`], nothing changes.
    pub fn restock_failed(
        &self,
        sku: &str,
        restock_id: &str,
        reason: &str,
    ) -> Result<bool, RestockRace> {
        let mut inner = self.lock();
        let Some(entry) = inner.skus.get_mut(sku) else {
            return Ok(false);
        };
        let current = !restock_id.is_empty() && entry.restock_id == restock_id;
        if !current {
            return Ok(false);
        }
        if entry.delivered_id == restock_id {
            return Err(RestockRace(format!(
                "restock {restock_id} of {sku} was delivered, it does not fail with {reason}"
            )));
        }
        if entry.level.restock_status == FAILED {
            if entry.level.restock_reason == reason {
                return Ok(true);
            }
            return Err(RestockRace(format!(
                "restock {restock_id} of {sku} already failed with {}, not {reason}",
                entry.level.restock_reason
            )));
        }
        if entry.level.restock_status != ORDERED {
            return Ok(false);
        }
        let before = entry.level.clone();
        entry.level.restock_status = FAILED.to_string();
        entry.level.restock_reason = reason.to_string();
        let after = entry.level.clone();
        self.changed(&before, &after);
        Ok(true)
    }

    /// The restock saga handles the supplier's delivery of `restock_id`: a [`RestockRace`] when that restock is the
    /// SKU's current one and has already failed it (a failure handled beside the delivery, not committed yet);
    /// otherwise, when that restock is the SKU's current one, the delivery is marked, so a failure of the same restock
    /// handled afterwards fails too ([`Stock::restock_failed`]). The delivery of an older restock marks nothing, so it
    /// never replaces the current restock's mark. The mark is set before the delivery's handling commits. When that handling is
    /// attempted again (it lost a version conflict), it marks again, which changes nothing. When it is never written at
    /// all (it fails for another reason, a store failure, and is parked), the mark stays: the restock's timeout then
    /// keeps failing on it, the SKU stays `ORDERED` with no `stock.RestockFailed` until the parked delivery is retried,
    /// and no later reservation asks for a restock meanwhile.
    pub fn delivering(&self, sku: &str, restock_id: &str) -> Result<(), RestockRace> {
        let mut inner = self.lock();
        let Some(entry) = inner.skus.get_mut(sku) else {
            return Ok(());
        };
        if restock_id.is_empty() {
            return Ok(());
        }
        if entry.restock_id != restock_id {
            return Ok(());
        }
        if entry.level.restock_status == FAILED {
            return Err(RestockRace(format!(
                "restock {restock_id} of {sku} was delivered after it failed"
            )));
        }
        entry.delivered_id = restock_id.to_string();
        Ok(())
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
                if let Some(event) = &reserved.reserved
                    && let Err(e) = events.publish(event, Some(&event.order_id)).await
                {
                    stock.unreserve(&cmd.order_id, &reserved);
                    return Err(not_published("stock.StockReserved", &e));
                }
                if let Some(low) = &reserved.low {
                    if let Err(e) = events.publish(low, Some(&low.sku)).await {
                        // The reservation happened and its event is out: only the restock order is taken back (the
                        // next reservation that leaves the level low orders it again), and the command succeeds.
                        stock.unlow(&reserved);
                        tracing::warn!(
                            "stock.StockLow of {} could not be published, its restock is taken back: {e}",
                            low.sku
                        );
                        return Ok(reserved.reply);
                    }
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
                        if let Err(e) = events.publish(&event, Some(&event.order_id)).await {
                            stock.unrelease(&event);
                            return Err(not_published("stock.StockReleased", &e));
                        }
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
                let done = stock.restock(&cmd.sku, cmd.quantity);
                let restocked = StockRestocked {
                    sku: cmd.sku.clone(),
                    quantity: cmd.quantity,
                    level: done.level.level,
                    at: now(),
                };
                if let Err(e) = events.publish(&restocked, Some(&restocked.sku)).await {
                    stock.unrestock(&cmd.sku, cmd.quantity, &done);
                    return Err(not_published("stock.StockRestocked", &e));
                }
                Ok(done.level)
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

/// A request body of the endpoint's fields, each of the JSON type the endpoint names (a string given as a number, an
/// integer given as a string or with a fractional part, a missing field: 400; an integer may be written `3.0` or
/// `3e0`, [`crate::http::integer`]).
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
    #[serde(deserialize_with = "crate::http::integer")]
    quantity: i64,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ReleaseBody {
    order_id: String,
}

#[derive(Deserialize)]
struct RestockBody {
    #[serde(deserialize_with = "crate::http::integer")]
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
    use axum::http::StatusCode;

    use super::{ReserveBody, RestockBody, Stock, body};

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
        let after = stock.restock("mug", 100).level;
        assert_eq!(
            (after.level, after.reserved, after.restock_status.as_str()),
            (115, 85, "DELIVERED")
        );
        // A restock of an SKU never ordered adds and leaves its status.
        let fresh = stock.restock("cup", 5).level;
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
        assert_eq!(stock.restock_failed("mug", "another", "TIMEOUT"), Ok(false));
        assert_eq!(
            stock.restock_failed("mug", &low.restock_id, "TIMEOUT"),
            Ok(true)
        );
        let l = stock.level("mug");
        assert_eq!(
            (l.restock_status.as_str(), l.restock_reason.as_str()),
            ("FAILED", "TIMEOUT")
        );
        // The same failure again (a handler run again) still counts, and changes nothing.
        assert_eq!(
            stock.restock_failed("mug", &low.restock_id, "TIMEOUT"),
            Ok(true)
        );
        // Restocked by hand: DELIVERED, and the late failure counts no more.
        let other = Stock::default();
        let low = other.reserve("o1", "mug", 85).unwrap().low.unwrap();
        other.restock("mug", 5);
        assert_eq!(
            other.restock_failed("mug", &low.restock_id, "TIMEOUT"),
            Ok(false)
        );
        assert_eq!(other.level("mug").restock_status, "DELIVERED");
    }

    #[test]
    fn two_outcomes_of_one_restock_race() {
        let stock = Stock::default();
        let low = stock.reserve("o1", "mug", 85).unwrap().low.unwrap();
        assert_eq!(
            stock.restock_failed("mug", &low.restock_id, "TIMEOUT"),
            Ok(true)
        );
        // Another reason meets the timeout's outcome before it committed: a race, nothing changes.
        assert!(
            stock
                .restock_failed("mug", &low.restock_id, "UNKNOWN_OUTCOME")
                .is_err()
        );
        assert_eq!(stock.level("mug").restock_reason, "TIMEOUT");
        // A delivery of the same restock, handled after the failure, meets it.
        assert!(stock.delivering("mug", &low.restock_id).is_err());
        assert_eq!(stock.delivering("mug", "another"), Ok(()));
    }

    #[test]
    fn a_failure_handled_after_the_delivery_of_its_restock_is_a_race() {
        // The delivery's handler runs first (it only marks and records stock.Restock), the timeout's beside it.
        let stock = Stock::default();
        let low = stock.reserve("o1", "mug", 85).unwrap().low.unwrap();
        assert_eq!(stock.delivering("mug", &low.restock_id), Ok(()));
        assert!(
            stock
                .restock_failed("mug", &low.restock_id, "TIMEOUT")
                .is_err()
        );
        assert_eq!(stock.level("mug").restock_status, "ORDERED");
        // The delivery's handling run again marks again; then its stock.Restock delivers the SKU.
        assert_eq!(stock.delivering("mug", &low.restock_id), Ok(()));
        assert_eq!(stock.restock("mug", 100).level.restock_status, "DELIVERED");
    }

    #[test]
    fn a_body_integer_is_any_number_with_an_integral_value() {
        for (raw, quantity) in [
            (r#"{"orderId": "o1", "quantity": 3}"#, 3),
            (r#"{"orderId": "o1", "quantity": 3.0}"#, 3),
            (r#"{"orderId": "o1", "quantity": 3e0}"#, 3),
            (r#"{"orderId": "o1", "quantity": 0.3E2}"#, 30),
            (
                r#"{"orderId": "o1", "quantity": 2147483647}"#,
                2_147_483_647,
            ),
            (
                r#"{"orderId": "o1", "quantity": 2147483647.0}"#,
                2_147_483_647,
            ),
        ] {
            let request: ReserveBody = body(raw.as_bytes()).unwrap();
            assert_eq!(request.quantity, quantity, "{raw}");
        }
        let restock: RestockBody = body(br#"{"quantity": 100.0}"#).unwrap();
        assert_eq!(restock.quantity, 100);
        for raw in [
            r#"{"orderId": "o1", "quantity": 3.5}"#,
            r#"{"orderId": "o1", "quantity": 0.35e1}"#,
            r#"{"orderId": "o1", "quantity": "3"}"#,
            r#"{"orderId": "o1", "quantity": true}"#,
            r#"{"orderId": "o1", "quantity": null}"#,
            r#"{"orderId": "o1"}"#,
            r#"{"orderId": "o1", "quantity": 1e30}"#,
            r#"{"orderId": "o1", "quantity": 9223372036854775808}"#,
            r#"{"orderId": "o1", "quantity": 3000000000}"#,
            r#"{"orderId": "o1", "quantity": 2147483648}"#,
            r#"{"orderId": "o1", "quantity": 3e9}"#,
        ] {
            let refused = body::<ReserveBody>(raw.as_bytes()).map(|r| r.quantity);
            assert!(
                matches!(&refused, Err(e) if e.status == StatusCode::BAD_REQUEST),
                "{raw}: {refused:?}"
            );
        }
        assert!(body::<RestockBody>(br#"{"quantity": 2.5}"#).is_err());
    }

    #[test]
    fn an_older_restocks_delivery_does_not_replace_the_current_restocks_mark() {
        let stock = Stock::default();
        let older = stock.reserve("o1", "mug", 85).unwrap().low.unwrap();
        // Restocked by hand, then low again: a newer restock is the SKU's current one.
        stock.restock("mug", 5);
        let current = stock.reserve("o2", "mug", 5).unwrap().low.unwrap();
        assert_ne!(older.restock_id, current.restock_id);
        assert_eq!(stock.delivering("mug", &current.restock_id), Ok(()));
        // The older restock's supplier delivers too: it marks nothing.
        assert_eq!(stock.delivering("mug", &older.restock_id), Ok(()));
        // The current restock's delivery is still marked: its failure handled beside it is still a race.
        assert!(
            stock
                .restock_failed("mug", &current.restock_id, "TIMEOUT")
                .is_err()
        );
        assert_eq!(stock.level("mug").restock_status, "ORDERED");
    }

    #[test]
    fn a_reservation_whose_event_is_not_published_is_taken_back() {
        let stock = Stock::default();
        stock.reserve("o0", "mug", 1).unwrap();
        let reserved = stock.reserve("o1", "mug", 84).unwrap();
        assert!(reserved.low.is_some());
        stock.unreserve("o1", &reserved);
        // The reservation, its units, its fact and its restock order are gone.
        assert_eq!(level(&stock, "mug"), (99, 1, "NONE".to_string()));
        assert_eq!(stock.facts("o1"), ("UNKNOWN".to_string(), vec![]));
        // Sent again, it reserves and asks for a restock again.
        let again = stock.reserve("o1", "mug", 84).unwrap();
        assert!(again.reserved.is_some() && again.low.is_some());
        assert_eq!(level(&stock, "mug"), (15, 85, "ORDERED".to_string()));
    }

    #[test]
    fn a_stock_low_that_is_not_published_takes_back_the_restock_order_alone() {
        let stock = Stock::default();
        let first = stock.reserve("o1", "mug", 85).unwrap();
        stock
            .restock_failed("mug", &first.low.as_ref().unwrap().restock_id, "TIMEOUT")
            .unwrap();
        let reserved = stock.reserve("o2", "mug", 1).unwrap();
        let low = reserved.low.clone().expect("a new restock");
        stock.unlow(&reserved);
        // The reservation stays; the SKU's restock is again the failed one it replaced.
        let l = stock.level("mug");
        assert_eq!(
            (
                l.level,
                l.restock_status.as_str(),
                l.restock_reason.as_str()
            ),
            (14, "FAILED", "TIMEOUT")
        );
        assert_eq!(stock.facts("o2").0, "RESERVED");
        // The next reservation asks for a restock again, with a new id.
        let next = stock
            .reserve("o3", "mug", 1)
            .unwrap()
            .low
            .expect("asked again");
        assert_ne!(next.restock_id, low.restock_id);
    }

    #[test]
    fn a_release_or_a_restock_whose_event_is_not_published_is_taken_back() {
        let stock = Stock::default();
        stock.reserve("o1", "mug", 85).unwrap();
        let released = stock.release("o1").unwrap();
        stock.unrelease(&released);
        assert_eq!(level(&stock, "mug"), (15, 85, "ORDERED".to_string()));
        let types = |order: &str| {
            stock
                .facts(order)
                .1
                .into_iter()
                .map(|f| f.type_name)
                .collect::<Vec<_>>()
        };
        assert_eq!(stock.facts("o1").0, "RESERVED");
        assert_eq!(types("o1"), ["stock.StockReserved"]);
        assert!(stock.release("o1").is_some(), "released again");

        let restocked = stock.restock("mug", 100);
        assert_eq!(restocked.level.restock_status, "DELIVERED");
        stock.unrestock("mug", 100, &restocked);
        assert_eq!(level(&stock, "mug"), (100, 0, "ORDERED".to_string()));
        // Units reserved between the change and the failed publish: the level never goes below 0, the change stands.
        stock.reserve("o2", "mug", 85).unwrap();
        let released = stock.release("o2").unwrap();
        stock.reserve("o3", "mug", 100).unwrap();
        stock.unrelease(&released);
        assert_eq!(level(&stock, "mug"), (0, 100, "ORDERED".to_string()));
        assert_eq!(stock.facts("o2").0, "RELEASED");
        let restocked = stock.restock("mug", 100);
        stock.reserve("o4", "mug", 70).unwrap();
        stock.unrestock("mug", 100, &restocked);
        let l = stock.level("mug");
        assert_eq!((l.level, l.restock_status.as_str()), (30, "DELIVERED"));
        // A restock that delivered nothing leaves the status alone when taken back.
        let plain = stock.restock("cup", 5);
        stock.unrestock("cup", 5, &plain);
        assert_eq!(level(&stock, "cup"), (100, 0, "NONE".to_string()));
    }
}

/// The handlers on an application on the in-memory stores whose outbox refuses every append while told to: a command
/// whose event cannot be published takes its change back and fails with the retryable marker.
#[cfg(test)]
mod publish_tests {
    use std::sync::Arc;
    use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
    use std::time::Duration;

    use futures::future::BoxFuture;
    use snodra_messaging::config::Config;
    use snodra_messaging::saga::Clock;
    use snodra_messaging::store::memory::MemoryStore;
    use snodra_messaging::store::{
        AppendListener, DeadLetterStore, ExternalCallStore, MessageStore, OutboxEntry, OutboxStore,
        ProcessedEventStore, ProcessorControlStore, SagaStores, StoreError, Tx, TxProvider,
    };
    use snodra_messaging::testing::InMemoryStores;
    use snodra_messaging::{MessagingError, SendOptions, SnodraMessaging};

    use super::{Stock, register};
    use crate::story_messages::{ReleaseStock, ReserveStock, Restock};

    /// The in-memory message store, with an outbox that refuses every append while `down` is set, except the first
    /// `passes` appends it lets through.
    #[derive(Clone)]
    struct FlakyStore {
        inner: MemoryStore,
        down: Arc<AtomicBool>,
        passes: Arc<AtomicUsize>,
    }

    struct FlakyOutbox {
        inner: Arc<dyn OutboxStore>,
        down: Arc<AtomicBool>,
        passes: Arc<AtomicUsize>,
    }

    impl FlakyOutbox {
        fn refused(&self) -> Option<StoreError> {
            if !self.down.load(Ordering::SeqCst) {
                return None;
            }
            let passed = self
                .passes
                .try_update(Ordering::SeqCst, Ordering::SeqCst, |n| n.checked_sub(1))
                .is_ok();
            (!passed)
                .then(|| StoreError::Failed(MessagingError::Storage("the outbox is down".into())))
        }
    }

    impl OutboxStore for FlakyOutbox {
        fn append<'a>(
            &'a self,
            tx: &'a mut Tx,
            entry: OutboxEntry,
        ) -> BoxFuture<'a, Result<(), StoreError>> {
            match self.refused() {
                Some(e) => Box::pin(async move { Err(e) }),
                None => self.inner.append(tx, entry),
            }
        }
        fn append_now(&self, entry: OutboxEntry) -> BoxFuture<'_, Result<(), StoreError>> {
            match self.refused() {
                Some(e) => Box::pin(async move { Err(e) }),
                None => self.inner.append_now(entry),
            }
        }
        fn claim<'a>(
            &'a self,
            owner: &'a str,
            lease: Duration,
            limit: usize,
        ) -> BoxFuture<'a, Result<Vec<OutboxEntry>, StoreError>> {
            self.inner.claim(owner, lease, limit)
        }
        fn mark_sent<'a>(&'a self, ids: &'a [String]) -> BoxFuture<'a, Result<(), StoreError>> {
            self.inner.mark_sent(ids)
        }
        fn mark_attempt_failed<'a>(
            &'a self,
            id: &'a str,
            error: &'a str,
        ) -> BoxFuture<'a, Result<(), StoreError>> {
            self.inner.mark_attempt_failed(id, error)
        }
        fn mark_failed<'a>(
            &'a self,
            id: &'a str,
            error: &'a str,
        ) -> BoxFuture<'a, Result<(), StoreError>> {
            self.inner.mark_failed(id, error)
        }
        fn purge(&self, sent_before_ms: i64) -> BoxFuture<'_, Result<u64, StoreError>> {
            self.inner.purge(sent_before_ms)
        }
        fn pending(&self) -> BoxFuture<'_, Result<u64, StoreError>> {
            self.inner.pending()
        }
        fn on_append(&self, wake: Arc<dyn Fn() + Send + Sync>) -> AppendListener {
            self.inner.on_append(wake)
        }
        fn oldest_pending(&self) -> BoxFuture<'_, Result<Option<i64>, StoreError>> {
            self.inner.oldest_pending()
        }
    }

    impl MessageStore for FlakyStore {
        fn name(&self) -> &'static str {
            "memory"
        }
        fn init_schema<'a>(&'a self, config: &'a Config) -> BoxFuture<'a, Result<(), StoreError>> {
            self.inner.init_schema(config)
        }
        fn use_clock(&self, clock: Clock) {
            self.inner.use_clock(clock)
        }
        fn tx(&self) -> Arc<dyn TxProvider> {
            self.inner.tx()
        }
        fn outbox(&self) -> Arc<dyn OutboxStore> {
            Arc::new(FlakyOutbox {
                inner: self.inner.outbox(),
                down: Arc::clone(&self.down),
                passes: Arc::clone(&self.passes),
            })
        }
        fn processed_events(&self) -> Arc<dyn ProcessedEventStore> {
            self.inner.processed_events()
        }
        fn dead_letters(&self) -> Arc<dyn DeadLetterStore> {
            self.inner.dead_letters()
        }
        fn processor_control(&self) -> Arc<dyn ProcessorControlStore> {
            self.inner.processor_control()
        }
        fn external_calls(&self) -> Arc<dyn ExternalCallStore> {
            self.inner.external_calls()
        }
        fn sagas(&self) -> SagaStores {
            self.inner.sagas()
        }
    }

    /// Whether `e` is the handler's failure with the retryable marker, as a caller (and a saga's relay) reads it.
    fn retryable(e: &MessagingError) -> bool {
        matches!(e, MessagingError::RemoteHandler { details, .. } if details == br#"{"snodra":"retryable"}"#)
    }

    #[tokio::test]
    async fn a_command_whose_event_cannot_be_published_fails_retryably() {
        let stores = InMemoryStores::new();
        let flaky = FlakyStore {
            inner: MemoryStore::new(),
            down: Arc::default(),
            passes: Arc::default(),
        };
        let stock = Stock::default();
        // The flaky store first: the event bus binds the first store's outbox it is given.
        let builder = SnodraMessaging::builder(stores.config("example-b"))
            .await
            .unwrap()
            .store(Arc::new(flaky.clone()))
            .event_store(Arc::new(stores.event_store().clone()));
        let app = register(builder, &stock).start().await.unwrap();
        let send = SendOptions::default;

        flaky.down.store(true, Ordering::SeqCst);
        let reserve = ReserveStock {
            order_id: "o1".into(),
            sku: "mug".into(),
            quantity: 85,
        };
        let e = app
            .commands()
            .send_command(&reserve, send())
            .await
            .unwrap_err();
        assert!(retryable(&e), "{e:?}");
        assert_eq!(stock.facts("o1").0, "UNKNOWN");
        assert_eq!(stock.level("mug").level, 100);

        flaky.down.store(false, Ordering::SeqCst);
        app.commands().send_command(&reserve, send()).await.unwrap();
        assert_eq!(stock.level("mug").restock_status, "ORDERED");

        flaky.down.store(true, Ordering::SeqCst);
        let release = ReleaseStock {
            order_id: "o1".into(),
        };
        let e = app
            .commands()
            .send_command(&release, send())
            .await
            .unwrap_err();
        assert!(retryable(&e), "{e:?}");
        assert_eq!(stock.facts("o1").0, "RESERVED");
        let restock = Restock {
            sku: "mug".into(),
            quantity: 100,
        };
        let e = app
            .commands()
            .send_command(&restock, send())
            .await
            .unwrap_err();
        assert!(retryable(&e), "{e:?}");
        let level = stock.level("mug");
        assert_eq!(
            (level.level, level.restock_status.as_str()),
            (15, "ORDERED")
        );
        app.shutdown().await;
    }

    #[tokio::test]
    async fn a_reservation_whose_stock_low_cannot_be_published_succeeds_without_its_restock() {
        let stores = InMemoryStores::new();
        let flaky = FlakyStore {
            inner: MemoryStore::new(),
            down: Arc::default(),
            passes: Arc::default(),
        };
        let stock = Stock::default();
        let builder = SnodraMessaging::builder(stores.config("example-b"))
            .await
            .unwrap()
            .store(Arc::new(flaky.clone()))
            .event_store(Arc::new(stores.event_store().clone()));
        let app = register(builder, &stock).start().await.unwrap();

        // stock.StockReserved goes out, stock.StockLow does not.
        flaky.passes.store(1, Ordering::SeqCst);
        flaky.down.store(true, Ordering::SeqCst);
        let reserve = ReserveStock {
            order_id: "o1".into(),
            sku: "mug".into(),
            quantity: 85,
        };
        let reply = app
            .commands()
            .send_command(&reserve, SendOptions::default())
            .await
            .unwrap();
        assert_eq!((reply.order_id.as_str(), reply.level), ("o1", 15));
        // The reservation stands; only the restock order is taken back.
        assert_eq!(stock.facts("o1").0, "RESERVED");
        let level = stock.level("mug");
        assert_eq!(
            (level.level, level.reserved, level.restock_status.as_str()),
            (15, 85, "NONE")
        );

        // The next reservation that leaves the level low orders the restock again.
        flaky.down.store(false, Ordering::SeqCst);
        let next = ReserveStock {
            order_id: "o2".into(),
            sku: "mug".into(),
            quantity: 1,
        };
        app.commands()
            .send_command(&next, SendOptions::default())
            .await
            .unwrap();
        assert_eq!(stock.level("mug").restock_status, "ORDERED");
        app.shutdown().await;
    }
}
