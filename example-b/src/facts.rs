//! The order facts (contracts/messages.md, "The order facts"): the shared query `examples.OrderFacts`, which all five
//! services serve, and its caller `GET /scatter/order-facts` (contracts/http.md). example-b answers with the status of
//! the order's reservation and the story events it published for the order (`stock.StockReserved`,
//! `stock.StockReleased`), as its [`Stock`] recorded them.

use axum::extract::State;
use axum::routing::get;
use axum::{Json, Router};
use snodra_messaging::SnodraMessagingBuilder;

use crate::http::{ApiError, AppState, Params};
use crate::shared::{Gather, gather};
use crate::stock::Stock;
use crate::story_messages::{OrderFacts, OrderFactsAnswer};

/// What this instance knows of `order_id`.
pub fn answer(stock: &Stock, service: &str, instance: &str, order_id: String) -> OrderFactsAnswer {
    let (status, facts) = stock.facts(&order_id);
    OrderFactsAnswer {
        service: service.to_string(),
        instance: instance.to_string(),
        order_id,
        status,
        facts,
    }
}

/// The `examples.OrderFacts` handler on `builder`.
pub fn register(
    builder: SnodraMessagingBuilder,
    service: &str,
    instance: &str,
    stock: &Stock,
) -> SnodraMessagingBuilder {
    let (service, instance, stock) = (service.to_string(), instance.to_string(), stock.clone());
    builder.shared_query_handler::<OrderFacts, _, _>(move |q, _ctx| {
        let answer = answer(&stock, &service, &instance, q.order_id);
        async move { Ok(answer) }
    })
}

pub fn routes() -> Router<AppState> {
    Router::new().route("/scatter/order-facts", get(scatter_order_facts))
}

async fn scatter_order_facts(
    State(state): State<AppState>,
    params: Params,
) -> Result<Json<Gather<OrderFactsAnswer>>, ApiError> {
    let order_id = params.text("orderId", None)?;
    Ok(Json(call_order_facts(&state, order_id).await?))
}

/// `examples.OrderFacts` of `order_id` as a scatter-gather to every live instance: `GET /scatter/order-facts`, and the
/// built-in schedule.
pub async fn call_order_facts(
    state: &AppState,
    order_id: String,
) -> Result<Gather<OrderFactsAnswer>, ApiError> {
    gather(state, &OrderFacts { order_id }, 0).await
}

#[cfg(test)]
mod tests {
    use super::answer;
    use crate::stock::Stock;

    #[test]
    fn the_answer_is_the_reservation_and_its_facts() {
        let stock = Stock::default();
        let unknown = answer(&stock, "example-b", "b1", "o1".into());
        assert_eq!(
            serde_json::to_value(&unknown).unwrap(),
            serde_json::json!({"service": "example-b", "instance": "b1", "orderId": "o1", "status": "UNKNOWN",
                               "facts": []})
        );
        stock.reserve("o1", "mug", 2).unwrap();
        let known = answer(&stock, "example-b", "b1", "o1".into());
        assert_eq!(known.status, "RESERVED");
        assert_eq!(known.facts.len(), 1);
        assert_eq!(known.facts[0].type_name, "stock.StockReserved");
    }
}
