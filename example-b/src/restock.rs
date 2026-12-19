//! The restock saga `stock.Restocking` (contracts/messages.md, "The story's sagas"): the partner, as supplier, restocks
//! an SKU whose stock went low, whatever way it answers.
//!
//! It starts on every [`StockLow`] (a new instance each time: the association is `jobId` = `restock-<restockId>` only),
//! sends [`OrderFromSupplier`] to this service's own idempotent adapter (below) and gives the supplier 30 seconds. The
//! supplier's answer arrives as [`SupplierDelivered`] on the webhook, on the partner topic (both through `partner.rs`,
//! one external source for both sagas), or from a poll the saga asks for (a `poll-` SKU makes it send [`PollSupplier`]
//! every 2 seconds). A delivery sends [`Restock`] of 100, always, and ends the saga. Otherwise the timeout (`TIMEOUT`) or
//! a command that failed for good (`SagaCommandFailed`, for example `UNKNOWN_OUTCOME`) fails the restock and ends it.
//!
//! **Failing a restock** reads and changes the stock of this instance: only while the SKU's current restock is this
//! saga's and is `ORDERED` does it become `FAILED` with the reason, and only then is [`RestockFailed`] published (the
//! status first, the event after, so a command that follows the event never meets the old status). A restock whose
//! SKU was restocked by hand meanwhile, or that a newer restock replaced, ends publishing nothing. The handler only
//! records ([`Stock`] is the instance's memory, not a sender).
//!
//! The library may run two handlings of one restock side by side (an event and a deadline) and keeps the one that
//! commits first. A failure that finds the SKU already failed by this restock with another reason, or finds this
//! restock's delivery already handled, and a delivery that finds the SKU failed by this restock, met the other outcome
//! before it committed: the handling fails (`RestockRace`). The library attempts an event's handling twice in quick
//! succession (a deadline's is left for its next claim), and by then finds the saga as the first one left it; an event's
//! handling that loses both attempts is parked as a saga failure, and nothing is sent or published for it. So a
//! delivered restock never leaves the SKU `FAILED`, and a `FAILED` SKU's reason is that of the event published.
//!
//! Every command the saga sends belongs to no order and carries the SKU as routing key.

use std::time::Duration;

use serde::de::IgnoredAny;
use serde::{Deserialize, Serialize};
use snodra_messaging::external::IdempotencyKey;
use snodra_messaging::saga::{FailureReason, SagaContext};
use snodra_messaging::{MessagingError, SagaDefinition, SnodraMessagingBuilder};

use crate::partner::{self, Partner, RESTOCK_JOB_PREFIX};
use crate::stock::{RESTOCK_QUANTITY, Stock};
use crate::story_messages::{
    OrderFromSupplier, PollSupplier, Restock, RestockFailed, StockLow, SupplierDelivered,
};

/// The saga's wire name.
pub const SAGA: &str = "stock.Restocking";
/// How long the supplier has before the restock fails (`PARTNER_TIMEOUT`).
pub const TIMEOUT: Duration = Duration::from_secs(30);
/// How often a `poll-` SKU's restock asks the supplier (`POLL_EVERY`).
pub const POLL_EVERY: Duration = Duration::from_secs(2);
pub const TIMEOUT_DEADLINE: &str = "supplier-timeout";
pub const POLL_DEADLINE: &str = "poll-supplier";
const POLL_PREFIX: &str = "poll-";

/// The saga's state, stored as JSON.
#[derive(Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Restocking {
    job_id: Option<String>,
    sku: Option<String>,
    restock_id: Option<String>,
    polls: u32,
}

/// The partner's job id of a restock: `restock-<restockId>`.
pub fn job_id_of(restock_id: &str) -> String {
    format!("{RESTOCK_JOB_PREFIX}{restock_id}")
}

/// The wire name of a failure reason (`UNKNOWN_OUTCOME`).
fn reason_name(reason: FailureReason) -> String {
    serde_json::to_value(reason)
        .ok()
        .and_then(|v| v.as_str().map(str::to_string))
        .unwrap_or_else(|| format!("{reason:?}"))
}

/// Fails the restock with `reason` ("Failing a restock"): publishes `RestockFailed` only when the stock took it.
fn fail(
    stock: &Stock,
    s: &Restocking,
    reason: String,
    ctx: &mut SagaContext,
) -> Result<(), MessagingError> {
    let sku = s.sku.clone().unwrap_or_default();
    let restock_id = s.restock_id.clone().unwrap_or_default();
    if stock.restock_failed(&sku, &restock_id, &reason)? {
        let failed = RestockFailed {
            job_id: s.job_id.clone().unwrap_or_default(),
            sku: sku.clone(),
            reason,
        };
        ctx.publish(&failed, Some(&sku))?;
    } else {
        tracing::info!(
            "restock {restock_id} of {sku} ends without failing it ({reason}): it is no longer the SKU's ordered restock"
        );
    }
    Ok(())
}

/// The saga on `stock`, the closure given to `builder.saga(SAGA, restock_saga(stock))`.
pub fn restock_saga(
    stock: Stock,
) -> impl FnOnce(SagaDefinition<Restocking>) -> SagaDefinition<Restocking> {
    move |d| {
        let (on_timeout, on_failure, on_delivery) = (stock.clone(), stock.clone(), stock);
        d.start_on::<StockLow>(
            "jobId",
            |e| Some(job_id_of(&e.restock_id)),
            |s, e, ctx| {
                if s.job_id.is_some() {
                    // The same StockLow delivered again: its restock is already under way.
                    return Ok(());
                }
                let job_id = job_id_of(&e.restock_id);
                s.job_id = Some(job_id.clone());
                s.sku = Some(e.sku.clone());
                s.restock_id = Some(e.restock_id.clone());
                ctx.send(
                    &OrderFromSupplier {
                        job_id,
                        sku: e.sku.clone(),
                    },
                    Some(&e.sku),
                )?;
                ctx.deadlines()
                    .schedule::<()>(TIMEOUT, TIMEOUT_DEADLINE, None)?;
                if e.sku.starts_with(POLL_PREFIX) {
                    ctx.deadlines()
                        .schedule::<()>(POLL_EVERY, POLL_DEADLINE, None)?;
                }
                Ok(())
            },
        )
        .on::<SupplierDelivered>(
            "jobId",
            |e| Some(e.job_id.clone()),
            move |s, e, ctx| {
                let sku = s.sku.clone().unwrap_or_else(|| e.sku.clone());
                let restock_id = s.restock_id.clone().unwrap_or_default();
                // Marks the delivery before this handling commits, so a failure of this restock handled beside it
                // fails; fails itself when such a failure was handled first (`Stock::delivering`).
                on_delivery.delivering(&sku, &restock_id)?;
                ctx.send(
                    &Restock {
                        sku: sku.clone(),
                        quantity: RESTOCK_QUANTITY,
                    },
                    Some(&sku),
                )
            },
        )
        .ending()
        .on_deadline::<IgnoredAny>(POLL_DEADLINE, |s, _, ctx| {
            s.polls += 1;
            let sku = s.sku.clone().unwrap_or_default();
            ctx.send(
                &PollSupplier {
                    job_id: s.job_id.clone().unwrap_or_default(),
                    attempt: s.polls,
                },
                Some(&sku),
            )?;
            ctx.deadlines()
                .schedule::<()>(POLL_EVERY, POLL_DEADLINE, None)?;
            Ok(())
        })
        .on_deadline::<IgnoredAny>(TIMEOUT_DEADLINE, move |s, _, ctx| {
            fail(&on_timeout, s, "TIMEOUT".into(), ctx)
        })
        .ending()
        .on_command_failed(move |s, e, ctx| {
            fail(&on_failure, s, reason_name(e.reason), ctx)?;
            ctx.end();
            Ok(())
        })
    }
}

/// The saga, its two supplier adapters (idempotent, as the banner's) and the handler of its failure on `builder`.
pub fn register(
    builder: SnodraMessagingBuilder,
    stock: &Stock,
    partner: &Partner,
) -> SnodraMessagingBuilder {
    let (submitting, polling) = (partner.clone(), partner.clone());
    let poll_events = builder.events();
    builder
        .saga(SAGA, restock_saga(stock.clone()))
        // The command's `idempotency-key` (`<sagaId>:<seq>`) goes to the partner, which takes one job per key.
        .idempotent_command_handler::<OrderFromSupplier, _, _>(
            IdempotencyKey::default(),
            false,
            move |cmd, ctx| {
                let partner = submitting.clone();
                async move {
                    let key = ctx.headers.get("idempotency-key").cloned().ok_or_else(|| {
                        MessagingError::InvalidMessage(format!(
                            "OrderFromSupplier {} arrived without an idempotency-key header",
                            cmd.job_id
                        ))
                    })?;
                    partner
                        .submit(&partner.job(&cmd.job_id, &cmd.sku), &key)
                        .await?;
                    tracing::info!("ordered the restock {} of {}", cmd.job_id, cmd.sku);
                    Ok(())
                }
            },
        )
        // One call per attempt number, however often the relay sends it.
        .idempotent_command_handler::<PollSupplier, _, _>(
            IdempotencyKey::From(|cmd, _| format!("poll:{}:{}", cmd.job_id, cmd.attempt)),
            false,
            move |cmd, _ctx| {
                let (partner, events) = (polling.clone(), poll_events.clone());
                async move {
                    if let Some(job) = partner::done(&partner, &cmd.job_id).await? {
                        let delivered = SupplierDelivered {
                            job_id: job.job_id,
                            sku: job.name,
                        };
                        partner::publish_answer(
                            &events,
                            &delivered,
                            &delivered.sku,
                            &delivered.job_id,
                        )
                        .await?;
                    }
                    Ok(())
                }
            },
        )
        .event_handler::<RestockFailed, _, _>(|e, _ctx| {
            // The saga already set the SKU's status (before it published this): nothing to apply here.
            tracing::info!("restock {} of {} failed: {}", e.job_id, e.sku, e.reason);
            async { Ok(()) }
        })
}

#[cfg(test)]
mod tests {
    use std::time::{Duration, SystemTime, UNIX_EPOCH};

    use snodra_messaging::saga::FailureReason;
    use snodra_messaging::saga::testing::SagaTestFixture;

    use super::{POLL_EVERY, Restocking, SAGA, TIMEOUT, restock_saga};
    use crate::stock::Stock;
    use crate::story_messages::{
        OrderFromSupplier, PollSupplier, Restock, RestockFailed, StockLow, SupplierDelivered,
    };

    /// 2026-11-30T12:00:00Z.
    fn t0() -> SystemTime {
        UNIX_EPOCH + Duration::from_secs(1_796_040_000)
    }

    fn fixture(stock: &Stock) -> SagaTestFixture<Restocking> {
        let mut fixture = SagaTestFixture::new(SAGA, restock_saga(stock.clone()));
        fixture.given_current_time(t0());
        fixture
    }

    fn low(sku: &str, restock_id: &str) -> StockLow {
        StockLow {
            sku: sku.into(),
            level: 15,
            restock_id: restock_id.into(),
            at: "2026-11-30T12:00:00.000Z".into(),
        }
    }

    /// A real low stock of `sku` on `stock` (85 of 100 reserved): the SKU's current restock is ORDERED.
    fn low_on(stock: &Stock, sku: &str) -> StockLow {
        stock.reserve("o1", sku, 85).unwrap().low.unwrap()
    }

    fn order(sku: &str, restock_id: &str) -> OrderFromSupplier {
        OrderFromSupplier {
            job_id: format!("restock-{restock_id}"),
            sku: sku.into(),
        }
    }

    #[test]
    fn stock_low_orders_from_the_supplier_and_gives_it_30_seconds() {
        fixture(&Stock::default())
            .when_event(&low("webhook-x", "r1"))
            .expect_active_sagas(1)
            .expect_association("jobId", "restock-r1")
            .expect_dispatched_commands(&[&order("webhook-x", "r1")])
            .expect_published_events(&[])
            .expect_scheduled_deadline("supplier-timeout", t0() + TIMEOUT);
    }

    #[test]
    fn every_stock_low_starts_a_restock_of_its_own() {
        fixture(&Stock::default())
            .when_event(&low("webhook-x", "r1"))
            .when_event(&low("webhook-x", "r2"))
            .expect_active_sagas(2)
            .expect_dispatched_commands(&[&order("webhook-x", "r1"), &order("webhook-x", "r2")]);
    }

    #[test]
    fn a_delivery_restocks_100_and_ends() {
        fixture(&Stock::default())
            .given_events(&[&low("webhook-x", "r1")])
            .when_event(&SupplierDelivered {
                job_id: "restock-r1".into(),
                sku: "webhook-x".into(),
            })
            .expect_dispatched_commands(&[&Restock {
                sku: "webhook-x".into(),
                quantity: 100,
            }])
            .expect_published_events(&[])
            .expect_saga_ended()
            .expect_no_scheduled_deadlines();
    }

    #[test]
    fn a_poll_sku_polls_every_2_seconds() {
        let poll = |attempt| PollSupplier {
            job_id: "restock-r1".into(),
            attempt,
        };
        fixture(&Stock::default())
            .given_events(&[&low("poll-x", "r1")])
            .expect_scheduled_deadline("poll-supplier", t0() + POLL_EVERY)
            .when_time_elapses(Duration::from_secs(5))
            .expect_dispatched_commands(&[&poll(1), &poll(2)])
            .expect_active_sagas(1);
    }

    #[test]
    fn a_sku_that_is_not_poll_never_polls() {
        fixture(&Stock::default())
            .given_events(&[&low("webhook-x", "r1")])
            .when_time_elapses(Duration::from_secs(29))
            .expect_dispatched_commands(&[])
            .expect_active_sagas(1);
    }

    #[test]
    fn a_silent_supplier_fails_the_restock_with_timeout() {
        let stock = Stock::default();
        let low = low_on(&stock, "silent-x");
        let job_id = format!("restock-{}", low.restock_id);
        let mut fixture = fixture(&stock);
        fixture
            .given_events(&[&low])
            .when_time_elapses(Duration::from_secs(29))
            .expect_published_events(&[])
            .expect_active_sagas(1)
            .when_time_elapses(Duration::from_secs(1))
            .expect_published_events(&[&RestockFailed {
                job_id,
                sku: "silent-x".into(),
                reason: "TIMEOUT".into(),
            }])
            .expect_saga_ended()
            .expect_no_scheduled_deadlines();
        let level = stock.level("silent-x");
        assert_eq!(
            (level.restock_status.as_str(), level.restock_reason.as_str()),
            ("FAILED", "TIMEOUT")
        );
    }

    #[test]
    fn an_unknown_outcome_fails_the_restock_at_once() {
        let stock = Stock::default();
        let low = low_on(&stock, "crash-x");
        let job_id = format!("restock-{}", low.restock_id);
        let mut fixture = fixture(&stock);
        fixture
            .given_events(&[&low])
            .when_command_failed(
                &order("crash-x", &low.restock_id),
                FailureReason::UnknownOutcome,
                "the partner broke the connection",
            )
            .expect_published_events(&[&RestockFailed {
                job_id,
                sku: "crash-x".into(),
                reason: "UNKNOWN_OUTCOME".into(),
            }])
            .expect_saga_ended()
            .expect_no_scheduled_deadlines();
        assert_eq!(stock.level("crash-x").restock_reason, "UNKNOWN_OUTCOME");
    }

    #[test]
    fn a_timeout_after_the_stock_was_restocked_by_hand_publishes_nothing() {
        let stock = Stock::default();
        let low = low_on(&stock, "silent-x");
        let mut fixture = fixture(&stock);
        fixture.given_events(&[&low]);
        stock.restock("silent-x", 5);
        fixture
            .when_time_elapses(TIMEOUT)
            .expect_published_events(&[])
            .expect_saga_ended()
            .expect_no_scheduled_deadlines();
        assert_eq!(stock.level("silent-x").restock_status, "DELIVERED");
    }

    #[test]
    fn a_timeout_of_an_older_restock_leaves_the_newer_one_alone() {
        let stock = Stock::default();
        let first = low_on(&stock, "silent-x");
        // 15 + 5 = 20, DELIVERED; one more reserved leaves 19: low again, a newer restock.
        stock.restock("silent-x", 5);
        let second = stock.reserve("o2", "silent-x", 1).unwrap().low.unwrap();
        let mut fixture = fixture(&stock);
        fixture
            .given_events(&[&first])
            .when_time_elapses(TIMEOUT)
            .expect_published_events(&[])
            .expect_saga_ended();
        assert_eq!(stock.level("silent-x").restock_status, "ORDERED");
        assert_ne!(first.restock_id, second.restock_id);
    }
}
