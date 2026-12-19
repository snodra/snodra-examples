//! The message types example-b handles, consumes, publishes or sends, as contracts/messages.md fixes them: wire
//! names, fields and replies, every one version 1.
//!
//! A type more than one service declares (the five shared queries, the five toy events, the audit note) declares the
//! checked-in schema of `contracts/schemas/` as its override, byte for byte: `schema = include_str!(..)` for the
//! payload or the event, `response_schema = include_str!(..)` on the request type for the whole response (its reply,
//! item or initial and update types have no wire name of their own). The other types are this service's own, and the
//! library generates their documents.
//!
//! `at` is an RFC 3339 timestamp kept as the text it was written as ([`now`] for the ones this service writes), so an
//! event this service shows (`GET /events/seen`, `GET /audit/handled`) is the event as it arrived, whichever library
//! wrote it.

use chrono::{SecondsFormat, Utc};
use serde::{Deserialize, Serialize};
use snodra_messaging::{
    Command, Event, MessageSchema, Query, StreamingQuery, SubscriptionQuery, message_type,
};

/// Now, as the `at` of a message: RFC 3339 in UTC with milliseconds and a trailing `Z`.
pub fn now() -> String {
    Utc::now().to_rfc3339_opts(SecondsFormat::Millis, true)
}

// ---- The toy of example-b (contracts/messages.md, "The toys") -------------------------------------------------------

/// Command owned by example-b: shout `text`.
#[derive(Serialize, Deserialize, Debug, Clone, MessageSchema)]
pub struct Shout {
    pub text: String,
}
/// Reply to [`Shout`]: the text in upper case.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct Shouted {
    pub text: String,
}
message_type!(Shout, "examples.Shout");
impl Command for Shout {
    type Reply = Shouted;
}

/// Query owned by example-b: reverse `text`.
#[derive(Serialize, Deserialize, Debug, Clone, MessageSchema)]
pub struct Reverse {
    pub text: String,
}
/// Reply to [`Reverse`]: the text reversed. No count.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct Reversed {
    pub text: String,
}
message_type!(Reverse, "examples.Reverse");
impl Query for Reverse {
    type Reply = Reversed;
}

/// Published while handling [`Shout`], keyed by the original text: `text` is the shouted text. Shared schema.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct TextShouted {
    pub text: String,
    pub at: String,
}
message_type!(
    TextShouted,
    "examples.TextShouted",
    schema = include_str!("../../contracts/schemas/examples.TextShouted.json")
);
impl Event for TextShouted {}

/// Published while handling [`Reverse`], keyed by the original text: `text` is the reversed text. Shared schema.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct TextReversed {
    pub text: String,
    pub at: String,
}
message_type!(
    TextReversed,
    "examples.TextReversed",
    schema = include_str!("../../contracts/schemas/examples.TextReversed.json")
);
impl Event for TextReversed {}

// ---- The other services' toy events, which every service consumes (shared schemas) ---------------------------------

/// Published by example-a while handling `examples.SendGreeting`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct GreetingDelivered {
    pub id: String,
    pub name: String,
    pub at: String,
}
message_type!(
    GreetingDelivered,
    "examples.GreetingDelivered",
    schema = include_str!("../../contracts/schemas/examples.GreetingDelivered.json")
);
impl Event for GreetingDelivered {}

/// Published by example-c while handling `examples.RollDice`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct DiceRolled {
    pub player: String,
    pub value: i64,
    pub at: String,
}
message_type!(
    DiceRolled,
    "examples.DiceRolled",
    schema = include_str!("../../contracts/schemas/examples.DiceRolled.json")
);
impl Event for DiceRolled {}

/// Published by example-d while handling `examples.FlipCoin`: `side` is `heads` or `tails`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct CoinFlipped {
    pub caller: String,
    pub side: String,
    pub at: String,
}
message_type!(
    CoinFlipped,
    "examples.CoinFlipped",
    schema = include_str!("../../contracts/schemas/examples.CoinFlipped.json")
);
impl Event for CoinFlipped {}

/// Published by example-e while handling `examples.CheckPalindrome`: `palindrome` is the reply's.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct PalindromeChecked {
    pub word: String,
    pub palindrome: bool,
    pub at: String,
}
message_type!(
    PalindromeChecked,
    "examples.PalindromeChecked",
    schema = include_str!("../../contracts/schemas/examples.PalindromeChecked.json")
);
impl Event for PalindromeChecked {}

// ---- The shared queries, which all five services serve (shared schemas) ---------------------------------------------

/// Shared query: how many of `item` the answering instance holds.
#[derive(Serialize, Deserialize, Debug, Clone, MessageSchema)]
pub struct Inventory {
    pub item: String,
}
/// Reply to [`Inventory`]: `count` is fixed per service, `answered` counts this instance's answers, this one included.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct InventoryLevel {
    pub service: String,
    pub instance: String,
    pub item: String,
    pub count: i64,
    pub answered: i64,
}
message_type!(
    Inventory,
    "examples.Inventory",
    schema = include_str!("../../contracts/schemas/examples.Inventory.json"),
    response_schema = include_str!("../../contracts/schemas/examples.Inventory.response.json")
);
impl Query for Inventory {
    type Reply = InventoryLevel;
}

/// Shared streaming query: `count` rows, the handler failing on row `failAt` when it is above 0.
#[derive(Serialize, Deserialize, Debug, Clone, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct Rows {
    pub count: i32,
    #[serde(default)]
    pub fail_at: i32,
}
/// One item of a [`Rows`] stream: the answering service and instance, and the row number `n` (1 to `count`).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct Row {
    pub service: String,
    pub instance: String,
    pub n: i32,
}
message_type!(
    Rows,
    "examples.Rows",
    schema = include_str!("../../contracts/schemas/examples.Rows.json"),
    response_schema = include_str!("../../contracts/schemas/examples.Rows.response.json")
);
impl StreamingQuery for Rows {
    type Item = Row;
}

/// Shared subscription query on the in-memory counter `name` of every instance.
#[derive(Serialize, Deserialize, Debug, Clone, MessageSchema)]
pub struct WatchCounter {
    pub name: String,
}
/// The initial result of [`WatchCounter`]: the current value of one instance's counter.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct Counter {
    pub service: String,
    pub instance: String,
    pub name: String,
    pub value: i64,
}
/// An update of [`WatchCounter`]: the counter `name` of `service` / `instance` now has `value`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct CounterChanged {
    pub service: String,
    pub instance: String,
    pub name: String,
    pub value: i64,
}
message_type!(
    WatchCounter,
    "examples.WatchCounter",
    schema = include_str!("../../contracts/schemas/examples.WatchCounter.json"),
    response_schema = include_str!("../../contracts/schemas/examples.WatchCounter.response.json")
);
impl SubscriptionQuery for WatchCounter {
    type Initial = Counter;
    type Update = CounterChanged;
}

/// Shared query: how many subscriptions the answering instance serves now. `scope` is reserved, always `all`.
#[derive(Serialize, Deserialize, Debug, Clone, MessageSchema)]
pub struct OpenSubscriptions {
    #[serde(default)]
    pub scope: String,
}
/// Reply to [`OpenSubscriptions`].
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct SubscriptionCount {
    pub service: String,
    pub instance: String,
    pub open: i64,
}
message_type!(
    OpenSubscriptions,
    "examples.OpenSubscriptions",
    schema = include_str!("../../contracts/schemas/examples.OpenSubscriptions.json"),
    response_schema =
        include_str!("../../contracts/schemas/examples.OpenSubscriptions.response.json")
);
impl Query for OpenSubscriptions {
    type Reply = SubscriptionCount;
}

// ---- The audit note, which every service publishes and consumes (shared schema) -------------------------------------

/// Published by `POST /audit/notes`, keyed by `key`; every service's `audit` processor handles it.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
pub struct AuditNote {
    pub key: String,
    pub text: String,
    pub at: String,
}
message_type!(
    AuditNote,
    "examples.AuditNote",
    schema = include_str!("../../contracts/schemas/examples.AuditNote.json")
);
impl Event for AuditNote {}

// ---- The banner saga (contracts/messages.md, "Partner sagas"), example-b's own --------------------------------------

/// Sent by the banner saga to this service's own adapter: print `text` as the banner `jobId`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct PrintBanner {
    pub job_id: String,
    pub text: String,
}
message_type!(PrintBanner, "examples.PrintBanner");
impl Command for PrintBanner {
    type Reply = ();
}

/// Sent by the banner saga for a `poll-` banner: ask the partner about `jobId`, poll number `attempt` (from 1).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct PollBannerJob {
    pub job_id: String,
    pub attempt: u32,
}
message_type!(PollBannerJob, "examples.PollBannerJob");
impl Command for PollBannerJob {
    type Reply = ();
}

/// The partner printed the banner `jobId` (reported by webhook, on the partner topic, or found by polling).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct BannerPrinted {
    pub job_id: String,
    pub text: String,
}
message_type!(BannerPrinted, "examples.BannerPrinted");
impl Event for BannerPrinted {}

/// The banner `jobId` was not printed: `reason` is `TIMEOUT` or the failure of a command the saga sent.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq, MessageSchema)]
#[serde(rename_all = "camelCase")]
pub struct BannerFailed {
    pub job_id: String,
    pub text: String,
    pub reason: String,
}
message_type!(BannerFailed, "examples.BannerFailed");
impl Event for BannerFailed {}

#[cfg(test)]
mod tests {
    use std::path::Path;

    use snodra_messaging::MessageType;

    use super::*;

    /// The checked-in file `contracts/schemas/<name>`.
    fn contract(name: &str) -> String {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../contracts/schemas")
            .join(name);
        std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
    }

    fn payload<T: MessageType>() -> (&'static str, Option<&'static str>) {
        (T::TYPE, T::SCHEMA_OVERRIDE)
    }

    fn response<T: MessageType>() -> (&'static str, Option<&'static str>) {
        (T::TYPE, T::RESPONSE_SCHEMA_OVERRIDE)
    }

    #[test]
    fn every_shared_type_declares_its_checked_in_schema_byte_for_byte() {
        let payloads = [
            payload::<GreetingDelivered>(),
            payload::<TextShouted>(),
            payload::<TextReversed>(),
            payload::<DiceRolled>(),
            payload::<CoinFlipped>(),
            payload::<PalindromeChecked>(),
            payload::<Inventory>(),
            payload::<Rows>(),
            payload::<WatchCounter>(),
            payload::<OpenSubscriptions>(),
            payload::<AuditNote>(),
        ];
        for (name, schema) in payloads {
            assert_eq!(
                schema,
                Some(contract(&format!("{name}.json")).as_str()),
                "{name}"
            );
        }
        let responses = [
            response::<Inventory>(),
            response::<Rows>(),
            response::<WatchCounter>(),
            response::<OpenSubscriptions>(),
        ];
        for (name, schema) in responses {
            assert_eq!(
                schema,
                Some(contract(&format!("{name}.response.json")).as_str()),
                "{name}"
            );
        }
    }

    #[test]
    fn the_own_types_have_no_override() {
        for (name, schema) in [
            payload::<Shout>(),
            payload::<Reverse>(),
            payload::<PrintBanner>(),
            payload::<PollBannerJob>(),
            payload::<BannerPrinted>(),
            payload::<BannerFailed>(),
        ] {
            assert_eq!(schema, None, "{name}");
        }
    }

    #[test]
    fn rows_writes_every_field_in_camel_case_and_reads_without_fail_at() {
        let rows = Rows {
            count: 3,
            fail_at: 0,
        };
        assert_eq!(
            serde_json::to_value(&rows).unwrap(),
            serde_json::json!({"count": 3, "failAt": 0})
        );
        let read: Rows = serde_json::from_str(r#"{"count": 2}"#).unwrap();
        assert_eq!((read.count, read.fail_at), (2, 0));
    }

    #[test]
    fn now_is_rfc_3339_in_utc_with_a_trailing_z() {
        let at = now();
        assert!(at.ends_with('Z'), "{at}");
        assert!(chrono::DateTime::parse_from_rfc3339(&at).is_ok(), "{at}");
    }
}
