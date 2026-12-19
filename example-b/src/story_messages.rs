//! The order story's message types example-b handles, consumes, publishes or sends (contracts/messages.md, "The
//! story"): the stock domain it owns, the nineteen story events every service consumes, the shared query
//! `examples.OrderFacts`, and the restock saga's private types. Every one is version 1.
//!
//! The nineteen story events and `examples.OrderFacts` are declared by all five services, so each declares the
//! checked-in schema of `contracts/schemas/` as its override, byte for byte. The stock's commands and queries are
//! handled by example-b only and the saga's types are private to it: the library generates their documents.
//!
//! Integers (`quantity`, `amount`, `level`, `reserved`, `attempt`) are `i64` (`u32` for `attempt`); `at` is kept as the
//! text it was written as, like the toy events.

use serde::{Deserialize, Serialize};
use snodra_messaging::{
    Command, Event, MessageSchema, Query, StreamingQuery, SubscriptionQuery, message_type,
};

/// Declares a story event with its checked-in schema `contracts/schemas/<wire name>.json`.
macro_rules! story_event {
    ($name:ident, $wire:literal) => {
        message_type!(
            $name,
            $wire,
            schema = include_str!(concat!("../../contracts/schemas/", $wire, ".json"))
        );
        impl Event for $name {}
    };
}

// ---- Stock (example-b): the commands and queries it owns ------------------------------------------------------------

/// An SKU as example-b keeps it, without its `restockId`: the reply of `stock.Restock` and `stock.GetStockLevel`, the
/// item of `stock.ListStock`, the initial result and the update of `stock.WatchStockLevel`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct StockLevel {
    pub sku: String,
    pub level: i64,
    pub reserved: i64,
    pub restock_status: String,
    pub restock_reason: String,
}

/// Command: reserve `quantity` of `sku` for the order `orderId`; fails when `quantity` is above the level.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct ReserveStock {
    pub order_id: String,
    pub sku: String,
    pub quantity: i64,
}
/// Reply to [`ReserveStock`]: `level` the SKU's level after the reservation (the first reply, for a repeat).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct StockReservation {
    pub order_id: String,
    pub sku: String,
    pub quantity: i64,
    pub level: i64,
}
message_type!(ReserveStock, "stock.ReserveStock");
impl Command for ReserveStock {
    type Reply = StockReservation;
}

/// Command: release the reservation of `orderId`, whatever its SKU. Never fails.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct ReleaseStock {
    pub order_id: String,
}
/// Reply to [`ReleaseStock`]: `released` `false` when there was nothing to release.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct StockRelease {
    pub order_id: String,
    pub released: bool,
}
message_type!(ReleaseStock, "stock.ReleaseStock");
impl Command for ReleaseStock {
    type Reply = StockRelease;
}

/// Command: add `quantity` to the level of `sku` (no id: every one adds).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct Restock {
    pub sku: String,
    pub quantity: i64,
}
message_type!(Restock, "stock.Restock");
impl Command for Restock {
    type Reply = StockLevel;
}

/// Query: the [`StockLevel`] of `sku` (its initial level when never touched).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct GetStockLevel {
    pub sku: String,
}
message_type!(GetStockLevel, "stock.GetStockLevel");
impl Query for GetStockLevel {
    type Reply = StockLevel;
}

/// Streaming query: the SKUs touched whose `sku` starts with `prefix`, in the order first touched.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct ListStock {
    pub prefix: String,
}
message_type!(ListStock, "stock.ListStock");
impl StreamingQuery for ListStock {
    type Item = StockLevel;
}

/// Subscription query on `sku`: an update each time its `level` or its `restockStatus` changes.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct WatchStockLevel {
    pub sku: String,
}
message_type!(WatchStockLevel, "stock.WatchStockLevel");
impl SubscriptionQuery for WatchStockLevel {
    type Initial = StockLevel;
    type Update = StockLevel;
}

// ---- The nineteen story events, which every service consumes (shared schemas) -----------------------------------------

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct OrderPlaced {
    pub order_id: String,
    pub customer: String,
    pub sku: String,
    pub quantity: i64,
    pub amount: i64,
    pub at: String,
}
story_event!(OrderPlaced, "orders.OrderPlaced");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct OrderConfirmed {
    pub order_id: String,
    pub at: String,
}
story_event!(OrderConfirmed, "orders.OrderConfirmed");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct OrderCancelled {
    pub order_id: String,
    pub reason: String,
    pub detail: String,
    pub at: String,
}
story_event!(OrderCancelled, "orders.OrderCancelled");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct OrderCompleted {
    pub order_id: String,
    pub at: String,
}
story_event!(OrderCompleted, "orders.OrderCompleted");

/// Published by example-b while handling [`ReserveStock`], keyed by `orderId`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct StockReserved {
    pub order_id: String,
    pub sku: String,
    pub quantity: i64,
    pub level: i64,
    pub at: String,
}
story_event!(StockReserved, "stock.StockReserved");

/// Published by example-b when a reservation is released, keyed by `orderId`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct StockReleased {
    pub order_id: String,
    pub sku: String,
    pub quantity: i64,
    pub level: i64,
    pub at: String,
}
story_event!(StockReleased, "stock.StockReleased");

/// Published by example-b while handling [`Restock`], keyed by `sku`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct StockRestocked {
    pub sku: String,
    pub quantity: i64,
    pub level: i64,
    pub at: String,
}
story_event!(StockRestocked, "stock.StockRestocked");

/// Published by example-b when a reservation leaves the level low while no restock is ordered, keyed by `sku`; it
/// starts the restock saga (`restock.rs`).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct StockLow {
    pub sku: String,
    pub level: i64,
    pub restock_id: String,
    pub at: String,
}
story_event!(StockLow, "stock.StockLow");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct PaymentAuthorized {
    pub payment_id: String,
    pub order_id: String,
    pub amount: i64,
    pub at: String,
}
story_event!(PaymentAuthorized, "payments.PaymentAuthorized");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct PaymentDeclined {
    pub payment_id: String,
    pub order_id: String,
    pub reason: String,
    pub at: String,
}
story_event!(PaymentDeclined, "payments.PaymentDeclined");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct PaymentCaptured {
    pub payment_id: String,
    pub order_id: String,
    pub amount: i64,
    pub at: String,
}
story_event!(PaymentCaptured, "payments.PaymentCaptured");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct PaymentRefunded {
    pub payment_id: String,
    pub order_id: String,
    pub amount: i64,
    pub at: String,
}
story_event!(PaymentRefunded, "payments.PaymentRefunded");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct ShipmentCreated {
    pub shipment_id: String,
    pub order_id: String,
    pub customer: String,
    pub at: String,
}
story_event!(ShipmentCreated, "shipping.ShipmentCreated");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct ShipmentDispatched {
    pub shipment_id: String,
    pub order_id: String,
    pub at: String,
}
story_event!(ShipmentDispatched, "shipping.ShipmentDispatched");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct ShipmentDelivered {
    pub shipment_id: String,
    pub order_id: String,
    pub at: String,
}
story_event!(ShipmentDelivered, "shipping.ShipmentDelivered");

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct ShipmentCancelled {
    pub shipment_id: String,
    pub order_id: String,
    pub reason: String,
    pub at: String,
}
story_event!(ShipmentCancelled, "shipping.ShipmentCancelled");

/// Published by example-e's invoicing saga when the invoice of `orderId` is issued.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct InvoiceIssued {
    pub invoice_id: String,
    pub order_id: String,
    pub customer: String,
    pub sku: String,
    pub amount: i64,
    pub number: String,
    pub at: String,
}
story_event!(InvoiceIssued, "billing.InvoiceIssued");

/// Published by example-e while handling `billing.VoidInvoice`, keyed by `orderId`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct InvoiceVoided {
    pub invoice_id: String,
    pub order_id: String,
    pub reason: String,
    pub at: String,
}
story_event!(InvoiceVoided, "billing.InvoiceVoided");

/// Published by example-e while handling `billing.CreditInvoice`, keyed by `orderId`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct CreditNoteIssued {
    pub credit_note_id: String,
    pub invoice_id: String,
    pub order_id: String,
    pub amount: i64,
    pub reason: String,
    pub at: String,
}
story_event!(CreditNoteIssued, "billing.CreditNoteIssued");

// ---- The order facts, which all five services serve (shared schemas) ------------------------------------------------

/// Shared query: what the answering instance knows of the order `orderId`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct OrderFacts {
    pub order_id: String,
}
/// One story event the instance published for the order: its wire name and its `at`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct Fact {
    #[serde(rename = "type")]
    pub type_name: String,
    pub at: String,
}
/// Reply to [`OrderFacts`]: on example-b `status` is that of the order's reservation (`UNKNOWN` when none).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct OrderFactsAnswer {
    pub service: String,
    pub instance: String,
    pub order_id: String,
    pub status: String,
    pub facts: Vec<Fact>,
}
message_type!(
    OrderFacts,
    "examples.OrderFacts",
    schema = include_str!("../../contracts/schemas/examples.OrderFacts.json"),
    response_schema = include_str!("../../contracts/schemas/examples.OrderFacts.response.json")
);
impl Query for OrderFacts {
    type Reply = OrderFactsAnswer;
}

// ---- The restock saga (contracts/messages.md, "The story's sagas"), example-b's own --------------------------------

/// Sent by the restock saga: submit the partner job `{jobId, name: sku}`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct OrderFromSupplier {
    pub job_id: String,
    pub sku: String,
}
message_type!(OrderFromSupplier, "stock.OrderFromSupplier");
impl Command for OrderFromSupplier {
    type Reply = ();
}

/// Sent by the restock saga for a `poll-` SKU: ask the partner about `jobId`, poll number `attempt` (from 1).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct PollSupplier {
    pub job_id: String,
    pub attempt: u32,
}
message_type!(PollSupplier, "stock.PollSupplier");
impl Command for PollSupplier {
    type Reply = ();
}

/// The supplier delivered the restock `jobId` of `sku` (reported by webhook, on the partner topic, or found by polling).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct SupplierDelivered {
    pub job_id: String,
    pub sku: String,
}
message_type!(SupplierDelivered, "stock.SupplierDelivered");
impl Event for SupplierDelivered {}

/// The restock `jobId` of `sku` was not delivered: `reason` is `TIMEOUT` or the failure of a command the saga sent.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct RestockFailed {
    pub job_id: String,
    pub sku: String,
    pub reason: String,
}
message_type!(RestockFailed, "stock.RestockFailed");
impl Event for RestockFailed {}

#[cfg(test)]
mod tests {
    use std::path::Path;

    use snodra_messaging::MessageType;

    use super::*;

    fn contract(name: &str) -> String {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../contracts/schemas")
            .join(name);
        std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
    }

    fn payload<T: MessageType>() -> (&'static str, Option<&'static str>) {
        (T::TYPE, T::SCHEMA_OVERRIDE)
    }

    #[test]
    fn every_story_event_and_the_order_facts_declare_their_checked_in_schemas() {
        let shared = [
            payload::<OrderPlaced>(),
            payload::<OrderConfirmed>(),
            payload::<OrderCancelled>(),
            payload::<OrderCompleted>(),
            payload::<StockReserved>(),
            payload::<StockReleased>(),
            payload::<StockRestocked>(),
            payload::<StockLow>(),
            payload::<PaymentAuthorized>(),
            payload::<PaymentDeclined>(),
            payload::<PaymentCaptured>(),
            payload::<PaymentRefunded>(),
            payload::<ShipmentCreated>(),
            payload::<ShipmentDispatched>(),
            payload::<ShipmentDelivered>(),
            payload::<ShipmentCancelled>(),
            payload::<InvoiceIssued>(),
            payload::<InvoiceVoided>(),
            payload::<CreditNoteIssued>(),
            payload::<OrderFacts>(),
        ];
        for (name, schema) in shared {
            assert_eq!(
                schema,
                Some(contract(&format!("{name}.json")).as_str()),
                "{name}"
            );
        }
        assert_eq!(
            OrderFacts::RESPONSE_SCHEMA_OVERRIDE,
            Some(contract("examples.OrderFacts.response.json").as_str())
        );
    }

    #[test]
    fn the_stock_and_saga_types_have_no_override() {
        for (name, schema) in [
            payload::<ReserveStock>(),
            payload::<ReleaseStock>(),
            payload::<Restock>(),
            payload::<GetStockLevel>(),
            payload::<ListStock>(),
            payload::<WatchStockLevel>(),
            payload::<OrderFromSupplier>(),
            payload::<PollSupplier>(),
            payload::<SupplierDelivered>(),
            payload::<RestockFailed>(),
        ] {
            assert_eq!(schema, None, "{name}");
        }
    }

    #[test]
    fn the_wire_fields_are_camel_case() {
        let level = StockLevel {
            sku: "mug-blue".into(),
            level: 98,
            reserved: 2,
            restock_status: "NONE".into(),
            restock_reason: String::new(),
        };
        assert_eq!(
            serde_json::to_value(&level).unwrap(),
            serde_json::json!({"sku": "mug-blue", "level": 98, "reserved": 2, "restockStatus": "NONE",
                               "restockReason": ""})
        );
        let fact = Fact {
            type_name: "stock.StockReserved".into(),
            at: "2026-11-30T12:00:00.456Z".into(),
        };
        assert_eq!(
            serde_json::to_value(&fact).unwrap(),
            serde_json::json!({"type": "stock.StockReserved", "at": "2026-11-30T12:00:00.456Z"})
        );
    }
}
