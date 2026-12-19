//! The six toy events and the nineteen story events, consumed by this service's `default` processor: every service's,
//! so this instance sees its own shouts, reversals and stock events and, across the ring, everyone else's toys and
//! story. It keeps the last [`CAPACITY`] in memory, newest last, for `GET /events/seen?type=&contains=`
//! (contracts/http.md).
//!
//! Each story event's handler records it and applies example-b's reaction, if it has one (contracts/messages.md,
//! "Plain event handlers"): `orders.OrderCancelled` releases the order's reservation exactly as `stock.ReleaseStock`
//! does (publishing `stock.StockReleased`; a publish that fails takes the release back and fails the handling, so it
//! is handled again, and the event is recorded only after the publish), `orders.OrderCompleted` commits it.

use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

use axum::extract::State;
use axum::routing::get;
use axum::{Json, Router};
use serde::Serialize;
use serde_json::Value;
use snodra_messaging::{Event, SnodraMessagingBuilder};

use crate::http::{AppState, Params};
use crate::messages::{
    CoinFlipped, DiceRolled, GreetingDelivered, PalindromeChecked, TextReversed, TextShouted,
};
use crate::stock::Stock;
use crate::story_messages::{
    CreditNoteIssued, InvoiceIssued, InvoiceVoided, OrderCancelled, OrderCompleted, OrderConfirmed,
    OrderPlaced, PaymentAuthorized, PaymentCaptured, PaymentDeclined, PaymentRefunded,
    ShipmentCancelled, ShipmentCreated, ShipmentDelivered, ShipmentDispatched, StockLow,
    StockReleased, StockReserved, StockRestocked,
};

/// How many events an instance keeps.
pub const CAPACITY: usize = 200;

/// One toy event as `GET /events/seen` shows it: its wire type and its JSON payload.
#[derive(Serialize, Debug, Clone, PartialEq)]
pub struct SeenEvent {
    #[serde(rename = "type")]
    pub type_name: String,
    pub payload: Value,
}

/// The toy events seen, newest last; cheap to clone.
#[derive(Clone, Default)]
pub struct EventsSeen(Arc<Mutex<VecDeque<SeenEvent>>>);

impl EventsSeen {
    pub fn add<E: Event>(&self, event: &E) {
        let payload = serde_json::to_value(event).unwrap_or(Value::Null);
        let mut events = self.0.lock().unwrap_or_else(|p| p.into_inner());
        events.push_back(SeenEvent {
            type_name: E::TYPE.to_string(),
            payload,
        });
        while events.len() > CAPACITY {
            events.pop_front();
        }
    }

    /// The events kept, of exactly `type_name` when given, and with a string value anywhere in the payload that
    /// contains `contains` (case-sensitive) when given.
    pub fn seen(&self, type_name: Option<&str>, contains: Option<&str>) -> Vec<SeenEvent> {
        let events = self.0.lock().unwrap_or_else(|p| p.into_inner());
        events
            .iter()
            .filter(|e| type_name.is_none_or(|t| e.type_name == t))
            .filter(|e| contains.is_none_or(|c| has_string_containing(&e.payload, c)))
            .cloned()
            .collect()
    }
}

/// Whether any string value of `json`, at any depth, contains `text`.
fn has_string_containing(json: &Value, text: &str) -> bool {
    match json {
        Value::String(s) => s.contains(text),
        Value::Array(items) => items.iter().any(|v| has_string_containing(v, text)),
        Value::Object(fields) => fields.values().any(|v| has_string_containing(v, text)),
        _ => false,
    }
}

/// The handlers of the `default` processor: the six toy events and the nineteen story events.
pub fn register(
    builder: SnodraMessagingBuilder,
    seen: &EventsSeen,
    stock: &Stock,
) -> SnodraMessagingBuilder {
    fn handler<E: Event>(
        builder: SnodraMessagingBuilder,
        seen: &EventsSeen,
    ) -> SnodraMessagingBuilder {
        let seen = seen.clone();
        builder.event_handler::<E, _, _>(move |e, _ctx| {
            seen.add(&e);
            async { Ok(()) }
        })
    }
    let builder = handler::<GreetingDelivered>(builder, seen);
    let builder = handler::<TextShouted>(builder, seen);
    let builder = handler::<TextReversed>(builder, seen);
    let builder = handler::<DiceRolled>(builder, seen);
    let builder = handler::<CoinFlipped>(builder, seen);
    let builder = handler::<PalindromeChecked>(builder, seen);

    let builder = handler::<OrderPlaced>(builder, seen);
    let builder = handler::<OrderConfirmed>(builder, seen);
    let builder = handler::<StockReserved>(builder, seen);
    let builder = handler::<StockReleased>(builder, seen);
    let builder = handler::<StockRestocked>(builder, seen);
    let builder = handler::<StockLow>(builder, seen);
    let builder = handler::<PaymentAuthorized>(builder, seen);
    let builder = handler::<PaymentDeclined>(builder, seen);
    let builder = handler::<PaymentCaptured>(builder, seen);
    let builder = handler::<PaymentRefunded>(builder, seen);
    let builder = handler::<ShipmentCreated>(builder, seen);
    let builder = handler::<ShipmentDispatched>(builder, seen);
    let builder = handler::<ShipmentDelivered>(builder, seen);
    let builder = handler::<ShipmentCancelled>(builder, seen);
    let builder = handler::<InvoiceIssued>(builder, seen);
    let builder = handler::<InvoiceVoided>(builder, seen);
    let builder = handler::<CreditNoteIssued>(builder, seen);

    let events = builder.events();
    let (cancelled_seen, completed_seen) = (seen.clone(), seen.clone());
    let (releasing, committing) = (stock.clone(), stock.clone());
    builder
        .event_handler::<OrderCancelled, _, _>(move |e, _ctx| {
            // Whichever comes first, this or stock.ReleaseStock, releases; the other finds nothing.
            let released = releasing.release(&e.order_id);
            let (events, stock, seen) = (events.clone(), releasing.clone(), cancelled_seen.clone());
            async move {
                if let Some(released) = released
                    && let Err(err) = events.publish(&released, Some(&released.order_id)).await
                {
                    // Taken back, and the event is handled again: recorded once, after the publish.
                    stock.unrelease(&released);
                    return Err(err);
                }
                seen.add(&e);
                Ok(())
            }
        })
        .event_handler::<OrderCompleted, _, _>(move |e, _ctx| {
            completed_seen.add(&e);
            committing.commit(&e.order_id);
            async { Ok(()) }
        })
}

pub fn routes() -> Router<AppState> {
    Router::new().route("/events/seen", get(events_seen))
}

async fn events_seen(State(state): State<AppState>, params: Params) -> Json<Vec<SeenEvent>> {
    Json(state.seen.seen(params.get("type"), params.get("contains")))
}

#[cfg(test)]
mod tests {
    use super::{CAPACITY, EventsSeen};
    use crate::messages::{DiceRolled, TextShouted};

    fn shouted(text: &str) -> TextShouted {
        TextShouted {
            text: text.into(),
            at: "2026-11-30T12:00:00.123Z".into(),
        }
    }

    #[test]
    fn events_are_kept_newest_last_with_their_type_and_payload() {
        let seen = EventsSeen::default();
        seen.add(&shouted("ADA"));
        seen.add(&DiceRolled {
            player: "Ada".into(),
            value: 4,
            at: "2026-11-30T12:00:01.456Z".into(),
        });
        let all = seen.seen(None, None);
        assert_eq!(all.len(), 2);
        assert_eq!(all[0].type_name, "examples.TextShouted");
        assert_eq!(
            all[1].payload,
            serde_json::json!({"player": "Ada", "value": 4, "at": "2026-11-30T12:00:01.456Z"})
        );
    }

    #[test]
    fn the_filters_match_the_type_exactly_and_any_string_case_sensitively() {
        let seen = EventsSeen::default();
        seen.add(&shouted("HELLO-ADA"));
        seen.add(&DiceRolled {
            player: "ada".into(),
            value: 4,
            at: "2026-11-30T12:00:01.456Z".into(),
        });
        assert_eq!(seen.seen(Some("examples.DiceRolled"), None).len(), 1);
        assert_eq!(seen.seen(Some("examples.Dice"), None).len(), 0);
        assert_eq!(seen.seen(None, Some("ADA")).len(), 1);
        assert_eq!(seen.seen(None, Some("ada")).len(), 1);
        assert_eq!(
            seen.seen(None, Some("12:00")).len(),
            2,
            "any field, `at` too"
        );
        assert_eq!(
            seen.seen(Some("examples.TextShouted"), Some("ada")).len(),
            0
        );
    }

    #[test]
    fn only_the_last_200_are_kept() {
        let seen = EventsSeen::default();
        for n in 0..CAPACITY + 5 {
            seen.add(&shouted(&format!("T{n}")));
        }
        let all = seen.seen(None, None);
        assert_eq!(all.len(), CAPACITY);
        assert_eq!(all[0].payload["text"], "T5");
    }
}
