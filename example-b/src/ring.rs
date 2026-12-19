//! The ring and the toy (contracts/http.md, "The ring and the toy"): `POST /ring/command` and `GET /ring/query` send
//! the neighbour's toy through the hub; `POST /toy/command` and `GET /toy/query` send this service's own
//! (`examples.Shout`, `examples.Reverse`), which the library answers in-process by default (a command, or a query not
//! registered as shared, that this instance handles), and through a hub when it sends everything through one, as in
//! the sandbox (`SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB`); with one instance the reply is this instance's.
//!
//! The neighbour's types are not this service's: they are sent by wire name. Each wire name has a small type below
//! whose payload is a JSON object (`{"<field>": value}`) and whose reply is any JSON value, so the reply is returned
//! exactly as the neighbour wrote it. A sender declares nothing to the hub, so these types have no schema to agree on.

use axum::Json;
use axum::Router;
use axum::body::Bytes;
use axum::extract::State;
use axum::routing::{get, post};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use snodra_messaging::hub::{CommandBus, QueryBus};
use snodra_messaging::{Command, MessageSchema, MessagingError, Query, SendOptions, message_type};

use crate::http::{ApiError, AppState, Params, body_value};
use crate::messages::{Reverse, Shout};

/// The toy of each service of the ring: its owner, the wire names of its command and query, and their value field.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RingToy {
    pub owner: &'static str,
    pub command: &'static str,
    pub query: &'static str,
    pub field: &'static str,
}

/// The five toys, in ring order (`example-a` → `example-b` → `example-c` → `example-d` → `example-e` → `example-a`).
pub const RING: [RingToy; 5] = [
    RingToy {
        owner: "example-a",
        command: "examples.SendGreeting",
        query: "examples.CountGreetings",
        field: "name",
    },
    RingToy {
        owner: "example-b",
        command: "examples.Shout",
        query: "examples.Reverse",
        field: "text",
    },
    RingToy {
        owner: "example-c",
        command: "examples.RollDice",
        query: "examples.CountRolls",
        field: "player",
    },
    RingToy {
        owner: "example-d",
        command: "examples.FlipCoin",
        query: "examples.CountFlips",
        field: "caller",
    },
    RingToy {
        owner: "example-e",
        command: "examples.CheckPalindrome",
        query: "examples.CountPalindromes",
        field: "word",
    },
];

/// The toy owned by `owner`.
pub fn toy_of(owner: &str) -> Option<RingToy> {
    RING.iter().copied().find(|toy| toy.owner == owner)
}

/// A request known by its wire name only: its JSON object, written and read as it is; the reply is any JSON.
macro_rules! by_name {
    ($name:ident, $wire:literal, $kind:ident) => {
        #[derive(Serialize, Deserialize, Debug, Clone, MessageSchema)]
        #[serde(transparent)]
        pub struct $name(pub Map<String, Value>);
        message_type!($name, $wire);
        impl $kind for $name {
            type Reply = Value;
        }
    };
}

by_name!(SendGreetingByName, "examples.SendGreeting", Command);
by_name!(CountGreetingsByName, "examples.CountGreetings", Query);
by_name!(ShoutByName, "examples.Shout", Command);
by_name!(ReverseByName, "examples.Reverse", Query);
by_name!(RollDiceByName, "examples.RollDice", Command);
by_name!(CountRollsByName, "examples.CountRolls", Query);
by_name!(FlipCoinByName, "examples.FlipCoin", Command);
by_name!(CountFlipsByName, "examples.CountFlips", Query);
by_name!(CheckPalindromeByName, "examples.CheckPalindrome", Command);
by_name!(CountPalindromesByName, "examples.CountPalindromes", Query);

/// What the ring and toy endpoints answer: the service that owns the type, the wire name sent, and the reply as
/// received.
#[derive(Serialize, Debug, PartialEq)]
pub struct ToyAnswer {
    pub target: String,
    #[serde(rename = "type")]
    pub type_name: String,
    pub reply: Value,
}

/// The payload of `toy`'s messages for `value`: `{"<field>": value}`.
fn payload(toy: &RingToy, value: &str) -> Map<String, Value> {
    let mut json = Map::new();
    json.insert(toy.field.to_string(), Value::String(value.to_string()));
    json
}

/// Sends `toy`'s command for `value` through the hub; the reply as received.
pub async fn send_command(
    bus: &CommandBus,
    toy: &RingToy,
    value: &str,
) -> Result<Value, MessagingError> {
    let json = payload(toy, value);
    let options = SendOptions::default();
    match toy.owner {
        "example-a" => bus.send(&SendGreetingByName(json), options).await,
        "example-b" => bus.send(&ShoutByName(json), options).await,
        "example-c" => bus.send(&RollDiceByName(json), options).await,
        "example-d" => bus.send(&FlipCoinByName(json), options).await,
        _ => bus.send(&CheckPalindromeByName(json), options).await,
    }
}

/// Sends `toy`'s query for `value` through the hub; the reply as received.
pub async fn send_query(
    bus: &QueryBus,
    toy: &RingToy,
    value: &str,
) -> Result<Value, MessagingError> {
    let json = payload(toy, value);
    let options = SendOptions::default();
    match toy.owner {
        "example-a" => bus.send(&CountGreetingsByName(json), options).await,
        "example-b" => bus.send(&ReverseByName(json), options).await,
        "example-c" => bus.send(&CountRollsByName(json), options).await,
        "example-d" => bus.send(&CountFlipsByName(json), options).await,
        _ => bus.send(&CountPalindromesByName(json), options).await,
    }
}

pub fn routes() -> Router<AppState> {
    Router::new()
        .route("/ring/command", post(ring_command))
        .route("/ring/query", get(ring_query))
        .route("/toy/command", post(toy_command))
        .route("/toy/query", get(toy_query))
}

fn neighbour(state: &AppState) -> RingToy {
    toy_of(&state.settings.neighbour).expect("the settings check the neighbour")
}

async fn ring_command(
    State(state): State<AppState>,
    body: Bytes,
) -> Result<Json<ToyAnswer>, ApiError> {
    let value = body_value(&body)?;
    Ok(Json(call_ring_command(&state, &value).await?))
}

async fn ring_query(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<ToyAnswer>, ApiError> {
    let value = params.text("value", None)?;
    Ok(Json(call_ring_query(&state, &value).await?))
}

async fn toy_command(
    State(state): State<AppState>,
    body: Bytes,
) -> Result<Json<ToyAnswer>, ApiError> {
    let value = body_value(&body)?;
    Ok(Json(call_toy_command(&state, &value).await?))
}

async fn toy_query(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<ToyAnswer>, ApiError> {
    let value = params.text("value", None)?;
    Ok(Json(call_toy_query(&state, &value).await?))
}

/// Sends the neighbour's toy command for `value` through the hub: `POST /ring/command`, and the built-in schedule.
pub async fn call_ring_command(state: &AppState, value: &str) -> Result<ToyAnswer, ApiError> {
    let toy = neighbour(state);
    let reply = send_command(state.app.commands(), &toy, value).await?;
    Ok(ToyAnswer {
        target: toy.owner.to_string(),
        type_name: toy.command.to_string(),
        reply,
    })
}

/// Sends the neighbour's toy query for `value` through the hub: `GET /ring/query`, and the built-in schedule.
pub async fn call_ring_query(state: &AppState, value: &str) -> Result<ToyAnswer, ApiError> {
    let toy = neighbour(state);
    let reply = send_query(state.app.queries(), &toy, value).await?;
    Ok(ToyAnswer {
        target: toy.owner.to_string(),
        type_name: toy.query.to_string(),
        reply,
    })
}

/// Sends this service's own `examples.Shout` for `value`: `POST /toy/command`, and the built-in schedule.
pub async fn call_toy_command(state: &AppState, value: &str) -> Result<ToyAnswer, ApiError> {
    let shouted = state
        .app
        .commands()
        .send(
            &Shout {
                text: value.to_string(),
            },
            SendOptions::default(),
        )
        .await?;
    Ok(ToyAnswer {
        target: state.settings.service.clone(),
        type_name: "examples.Shout".to_string(),
        reply: serde_json::to_value(shouted).map_err(MessagingError::from)?,
    })
}

/// Sends this service's own `examples.Reverse` for `value`: `GET /toy/query`, and the built-in schedule.
pub async fn call_toy_query(state: &AppState, value: &str) -> Result<ToyAnswer, ApiError> {
    let reversed = state
        .app
        .queries()
        .send(
            &Reverse {
                text: value.to_string(),
            },
            SendOptions::default(),
        )
        .await?;
    Ok(ToyAnswer {
        target: state.settings.service.clone(),
        type_name: "examples.Reverse".to_string(),
        reply: serde_json::to_value(reversed).map_err(MessagingError::from)?,
    })
}

#[cfg(test)]
mod tests {
    use snodra_messaging::MessageType;

    use super::{CountRollsByName, RING, RollDiceByName, ShoutByName, payload, toy_of};

    #[test]
    fn the_ring_runs_a_b_c_d_e_and_names_each_toy() {
        let owners: Vec<_> = RING.iter().map(|t| t.owner).collect();
        assert_eq!(
            owners,
            [
                "example-a",
                "example-b",
                "example-c",
                "example-d",
                "example-e"
            ]
        );
        let c = toy_of("example-c").unwrap();
        assert_eq!(
            (c.command, c.query, c.field),
            ("examples.RollDice", "examples.CountRolls", "player")
        );
        let e = toy_of("example-e").unwrap();
        assert_eq!(
            (e.command, e.query, e.field),
            (
                "examples.CheckPalindrome",
                "examples.CountPalindromes",
                "word"
            )
        );
        assert!(toy_of("example-z").is_none());
    }

    #[test]
    fn a_message_by_name_carries_the_wire_name_and_the_one_field() {
        assert_eq!(RollDiceByName::TYPE, "examples.RollDice");
        assert_eq!(CountRollsByName::TYPE, "examples.CountRolls");
        assert_eq!(ShoutByName::TYPE, "examples.Shout");
        let json = payload(&toy_of("example-c").unwrap(), "Ada");
        assert_eq!(
            serde_json::to_value(RollDiceByName(json)).unwrap(),
            serde_json::json!({"player": "Ada"})
        );
    }

    #[test]
    fn every_wire_name_of_the_ring_has_a_message_by_name() {
        use super::*;
        let names = [
            SendGreetingByName::TYPE,
            CountGreetingsByName::TYPE,
            ShoutByName::TYPE,
            ReverseByName::TYPE,
            RollDiceByName::TYPE,
            CountRollsByName::TYPE,
            FlipCoinByName::TYPE,
            CountFlipsByName::TYPE,
            CheckPalindromeByName::TYPE,
            CountPalindromesByName::TYPE,
        ];
        for toy in RING {
            assert!(names.contains(&toy.command), "{}", toy.command);
            assert!(names.contains(&toy.query), "{}", toy.query);
        }
    }
}
