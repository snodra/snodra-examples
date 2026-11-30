//! The built-in schedule (contracts/http.md, "GET /schedule"): while it is on, once registered with a hub, this
//! instance runs a round after a wait drawn uniformly between the bounds (from a generator seeded with its instance's
//! host name), again and again. A round calls the same functions the HTTP endpoints call, in the contract's order, and
//! goes on after a failed step; it logs one line.
//!
//! | Variable | Default | Meaning |
//! |---|---|---|
//! | `EXAMPLES_SCHEDULE` | `on` | `on` or `off` |
//! | `EXAMPLES_SCHEDULE_MIN` | `30s` | the shortest wait before a round: a whole number followed by `ms`, `s` or `m` |
//! | `EXAMPLES_SCHEDULE_MAX` | `60s` | the longest, not below the shortest |

use std::sync::Mutex;
use std::time::Duration;

use axum::Json;
use axum::extract::State;
use serde::Serialize;

use crate::http::{ApiError, AppState};
use crate::messages::now;
use crate::settings::SettingsError;
use crate::{audit, facts, ring, shared, stock};

/// How long `counter.subscribe` waits for the initial result, and then for the update of its own increment.
const SUBSCRIBE_TIMEOUT: Duration = Duration::from_secs(5);
/// How long one wait for the hub's confirmation of the registration lasts before the next.
const REGISTRATION_WAIT: Duration = Duration::from_secs(5);

/// The schedule's settings; `min_text` and `max_text` are the bounds as given, which `GET /schedule` shows.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ScheduleSettings {
    pub enabled: bool,
    pub min: Duration,
    pub max: Duration,
    pub min_text: String,
    pub max_text: String,
}

impl ScheduleSettings {
    /// The settings from the process environment.
    pub fn from_env() -> Result<ScheduleSettings, SettingsError> {
        ScheduleSettings::from_lookup(|name| std::env::var(name).ok())
    }

    /// The settings over any variable lookup; a blank variable counts as unset. A wrong value is an error whose text
    /// is `<VARIABLE>: <what is wrong>`.
    pub fn from_lookup(
        lookup: impl Fn(&str) -> Option<String>,
    ) -> Result<ScheduleSettings, SettingsError> {
        let var = |name: &str, default: &str| {
            lookup(name)
                .map(|v| v.trim().to_string())
                .filter(|v| !v.is_empty())
                .unwrap_or_else(|| default.to_string())
        };
        let switch = var("EXAMPLES_SCHEDULE", "on");
        if switch != "on" && switch != "off" {
            return Err(SettingsError(format!(
                "EXAMPLES_SCHEDULE: '{switch}' is neither on nor off"
            )));
        }
        let min_text = var("EXAMPLES_SCHEDULE_MIN", "30s");
        let max_text = var("EXAMPLES_SCHEDULE_MAX", "60s");
        let min = duration("EXAMPLES_SCHEDULE_MIN", &min_text)?;
        let max = duration("EXAMPLES_SCHEDULE_MAX", &max_text)?;
        if min > max {
            return Err(SettingsError(format!(
                "EXAMPLES_SCHEDULE_MIN: {min_text} is greater than EXAMPLES_SCHEDULE_MAX ({max_text})"
            )));
        }
        Ok(ScheduleSettings {
            enabled: switch == "on",
            min,
            max,
            min_text,
            max_text,
        })
    }
}

/// `text` as a duration: a whole number followed by `ms`, `s` or `m`.
fn duration(name: &str, text: &str) -> Result<Duration, SettingsError> {
    let refused = || {
        SettingsError(format!(
            "{name}: '{text}' is not a duration (a whole number followed by ms, s or m)"
        ))
    };
    let (amount, unit) = if let Some(amount) = text.strip_suffix("ms") {
        (amount, 1)
    } else if let Some(amount) = text.strip_suffix('s') {
        (amount, 1_000)
    } else if let Some(amount) = text.strip_suffix('m') {
        (amount, 60_000)
    } else {
        return Err(refused());
    };
    if amount.is_empty() || !amount.bytes().all(|b| b.is_ascii_digit()) {
        return Err(refused());
    }
    let too_large = || SettingsError(format!("{name}: '{text}' is too large"));
    let amount: u64 = amount.parse().map_err(|_| too_large())?;
    let millis = amount.checked_mul(unit).ok_or_else(too_large)?;
    Ok(Duration::from_millis(millis))
}

/// `GET /schedule`'s answer: the settings, the rounds run so far, and the last one (`null` before the first).
#[derive(Serialize, Debug, Clone, PartialEq, Eq)]
pub struct ScheduleView {
    pub enabled: bool,
    pub min: String,
    pub max: String,
    pub rounds: u64,
    pub last: Option<RoundView>,
}

/// One round: its number, when it started, `ok` when every step was ok (else `failed`), and its steps in order.
#[derive(Serialize, Debug, Clone, PartialEq, Eq)]
pub struct RoundView {
    pub round: u64,
    pub at: String,
    pub outcome: &'static str,
    pub steps: Vec<StepView>,
}

/// One step of a round: its name, whether it was ok, and what went wrong (text, `null` when ok).
#[derive(Serialize, Debug, Clone, PartialEq, Eq)]
pub struct StepView {
    pub step: &'static str,
    pub ok: bool,
    pub error: Option<String>,
}

/// The schedule's settings and what it has done.
pub struct Schedule {
    pub settings: ScheduleSettings,
    view: Mutex<ScheduleView>,
}

impl Schedule {
    pub fn new(settings: ScheduleSettings) -> Schedule {
        let view = ScheduleView {
            enabled: settings.enabled,
            min: settings.min_text.clone(),
            max: settings.max_text.clone(),
            rounds: 0,
            last: None,
        };
        Schedule {
            settings,
            view: Mutex::new(view),
        }
    }

    pub fn view(&self) -> ScheduleView {
        self.view.lock().unwrap_or_else(|p| p.into_inner()).clone()
    }

    fn record(&self, round: RoundView) {
        let mut view = self.view.lock().unwrap_or_else(|p| p.into_inner());
        view.rounds = round.round;
        view.last = Some(round);
    }
}

/// `GET /schedule`.
pub async fn get_schedule(State(state): State<AppState>) -> Json<ScheduleView> {
    Json(state.schedule.view())
}

/// A run: 6 lower-case hex characters from the OS-seeded keys of the standard library's `RandomState`, never from
/// the schedule's generator (seeded by host name, it would repeat after a restart).
pub fn new_run() -> String {
    use std::hash::{BuildHasher, Hasher};
    let mut hasher = std::collections::hash_map::RandomState::new().build_hasher();
    hasher.write_u64(0);
    format!("{:06x}", hasher.finish() & 0xff_ffff)
}

/// The value `v` of round `r` of the run `run`: `<service>-<run>-r<r>`.
pub fn round_value(service: &str, run: &str, r: u64) -> String {
    format!("{service}-{run}-r{r}")
}

/// The toy command's value in round `r`, whose value is `v`: on the services with a partner saga (`example-a`,
/// `example-b`) the prefix makes the partner answer by webhook, by polling or on the topic in turn; elsewhere `v` as
/// it is.
pub fn toy_value(service: &str, v: &str, r: u64) -> String {
    let v = v.to_string();
    if service != "example-a" && service != "example-b" {
        return v;
    }
    match r % 4 {
        0 => format!("webhook-{v}"),
        1 => format!("poll-{v}"),
        2 => format!("topic-{v}"),
        _ => v,
    }
}

/// The story's value in round `r`, whose value is `v`: the prefix makes the partner answer by webhook, by polling or
/// on the topic in turn, `v` as it is every fourth round.
pub fn story_value(v: &str, r: u64) -> String {
    match r % 4 {
        0 => format!("webhook-{v}"),
        1 => format!("poll-{v}"),
        2 => format!("topic-{v}"),
        _ => v.to_string(),
    }
}

/// How much `story.command` reserves of a fresh SKU: the level falls to the low level, so the restock saga runs.
const STORY_QUANTITY: i64 = 85;

/// A small generator (SplitMix64) seeded with a hash (FNV-1a) of the instance's host name.
struct Generator(u64);

impl Generator {
    fn seeded(instance: &str) -> Generator {
        let seed = instance.bytes().fold(0xcbf2_9ce4_8422_2325_u64, |h, b| {
            (h ^ u64::from(b)).wrapping_mul(0x0000_0100_0000_01b3)
        });
        Generator(seed)
    }

    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        z ^ (z >> 31)
    }

    /// Uniform between `min` and `max`, both included, to the millisecond.
    fn between(&mut self, min: Duration, max: Duration) -> Duration {
        let (low, high) = (min.as_millis() as u64, max.as_millis() as u64);
        Duration::from_millis(low + self.next() % (high - low).saturating_add(1))
    }
}

/// Runs the schedule until the task is aborted (the service stops): nothing when it is off; else, once a hub has
/// confirmed the registration, a round after each wait.
pub async fn run(state: AppState) {
    let settings = state.schedule.settings.clone();
    if !settings.enabled {
        return;
    }
    while !state.app.await_hub(REGISTRATION_WAIT).await {}
    let mut generator = Generator::seeded(&state.settings.instance);
    let run = new_run();
    let mut r = 0;
    loop {
        tokio::time::sleep(generator.between(settings.min, settings.max)).await;
        r += 1;
        let result = round(&state, &run, r).await;
        let failed: Vec<_> = result
            .steps
            .iter()
            .filter(|s| !s.ok)
            .map(|s| s.step)
            .collect();
        tracing::info!(
            "schedule round={r} outcome={} failed={}",
            result.outcome,
            failed.join(",")
        );
        state.schedule.record(result);
    }
}

/// A step's outcome as `GET /schedule` shows it.
fn step<T>(name: &'static str, result: Result<T, ApiError>) -> StepView {
    match result {
        Ok(_) => StepView {
            step: name,
            ok: true,
            error: None,
        },
        Err(e) => StepView {
            step: name,
            ok: false,
            error: Some(format!("{}: {}", e.code, e.message)),
        },
    }
}

/// Round `r` of the run `run`: every step in order, with `v` = `<service>-<run>-r<r>`.
async fn round(state: &AppState, run: &str, r: u64) -> RoundView {
    let at = now();
    let service = &state.settings.service;
    let v = round_value(service, run, r);
    let mut steps = Vec::with_capacity(11);
    let sku = story_value(&v, r);
    steps.push(step(
        "story.command",
        stock::call_reserve(state, sku.clone(), v.clone(), STORY_QUANTITY).await,
    ));
    steps.push(step("story.query", stock::call_level(state, sku).await));
    let value = toy_value(service, &v, r);
    steps.push(step(
        "toy.command",
        ring::call_toy_command(state, &value).await,
    ));
    steps.push(step("toy.query", ring::call_toy_query(state, &v).await));
    steps.push(step(
        "ring.command",
        ring::call_ring_command(state, &v).await,
    ));
    steps.push(step("ring.query", ring::call_ring_query(state, &v).await));
    steps.push(step(
        "inventory.scatter",
        shared::scatter(state, "widget".to_string(), 0).await,
    ));
    steps.push(step(
        "facts.scatter",
        facts::call_order_facts(state, v.clone()).await,
    ));
    let rows = shared::RowsRequest {
        count: 20,
        credit: 8,
        max_results: 0,
        take: 0,
        fail_at: 0,
    };
    steps.push(step("rows.stream", shared::collect_rows(state, rows).await));
    let increment = || {
        shared::increment(&state.counters, &state.app.emitter(), &v);
    };
    let watched = shared::watch_counter(state, v.clone(), 1, SUBSCRIBE_TIMEOUT, increment)
        .await
        .and_then(|watch| {
            let own = watch.updates.iter().any(|u| {
                u.service == state.settings.service && u.instance == state.settings.instance
            });
            if own {
                Ok(watch)
            } else {
                Err(ApiError {
                    status: axum::http::StatusCode::GATEWAY_TIMEOUT,
                    code: "TIMEOUT",
                    message: format!(
                        "no update of its own increment within {} ms",
                        SUBSCRIBE_TIMEOUT.as_millis()
                    ),
                })
            }
        });
    steps.push(step("counter.subscribe", watched));
    let text = if r.is_multiple_of(6) {
        format!("fail-{v}")
    } else {
        v.clone()
    };
    steps.push(step(
        "audit.note",
        audit::publish_note(state, v.clone(), text).await,
    ));
    let outcome = if steps.iter().all(|s| s.ok) {
        "ok"
    } else {
        "failed"
    };
    RoundView {
        round: r,
        at,
        outcome,
        steps,
    }
}

#[cfg(test)]
mod tests {
    use std::collections::{HashMap, HashSet};
    use std::time::Duration;

    use super::{ScheduleSettings, new_run, round_value, story_value, toy_value};

    #[test]
    fn a_round_value_is_the_service_the_run_and_the_round() {
        let v = round_value("example-b", &new_run(), 7);
        let (head, round) = v.rsplit_once("-r").unwrap();
        let run = head.strip_prefix("example-b-").unwrap();
        assert_eq!(round, "7", "{v}");
        assert_eq!(run.len(), 6, "{v}");
        assert!(
            run.bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)),
            "{v}"
        );
    }

    #[test]
    fn two_runs_differ() {
        let runs: HashSet<String> = (0..20).map(|_| new_run()).collect();
        assert!(runs.len() > 1);
    }

    #[test]
    fn the_toy_value_carries_the_partner_prefix_on_example_a_and_example_b_only() {
        let v = "example-b-3fa9c1-r4";
        assert_eq!(toy_value("example-b", v, 4), format!("webhook-{v}"));
        assert_eq!(toy_value("example-a", v, 5), format!("poll-{v}"));
        assert_eq!(toy_value("example-b", v, 6), format!("topic-{v}"));
        assert_eq!(toy_value("example-b", v, 7), v);
        assert_eq!(toy_value("example-c", v, 4), v);
    }

    #[test]
    fn the_story_value_carries_the_partner_prefix_by_r_mod_4() {
        assert_eq!(story_value("x", 4), "webhook-x");
        assert_eq!(story_value("x", 5), "poll-x");
        assert_eq!(story_value("x", 6), "topic-x");
        assert_eq!(story_value("x", 7), "x");
    }

    fn settings(vars: &[(&str, &str)]) -> Result<ScheduleSettings, String> {
        let vars: HashMap<String, String> = vars
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect();
        ScheduleSettings::from_lookup(|name| vars.get(name).cloned()).map_err(|e| e.to_string())
    }

    #[test]
    fn the_defaults_are_on_30_s_and_60_s() {
        let s = settings(&[]).unwrap();
        assert!(s.enabled);
        assert_eq!(s.min, Duration::from_secs(30));
        assert_eq!(s.max, Duration::from_secs(60));
        assert_eq!((s.min_text.as_str(), s.max_text.as_str()), ("30s", "60s"));
    }

    #[test]
    fn off_switches_the_schedule_off() {
        assert!(!settings(&[("EXAMPLES_SCHEDULE", "off")]).unwrap().enabled);
    }

    #[test]
    fn a_switch_that_is_neither_on_nor_off_is_refused() {
        let error = settings(&[("EXAMPLES_SCHEDULE", "maybe")]).unwrap_err();
        assert!(error.starts_with("EXAMPLES_SCHEDULE: "), "{error}");
    }

    #[test]
    fn a_duration_that_is_none_is_refused() {
        let error = settings(&[("EXAMPLES_SCHEDULE_MIN", "abc")]).unwrap_err();
        assert!(error.starts_with("EXAMPLES_SCHEDULE_MIN: "), "{error}");
    }

    #[test]
    fn a_minimum_above_the_maximum_is_refused() {
        let error = settings(&[
            ("EXAMPLES_SCHEDULE_MIN", "90s"),
            ("EXAMPLES_SCHEDULE_MAX", "60s"),
        ])
        .unwrap_err();
        assert!(error.starts_with("EXAMPLES_SCHEDULE_MIN: "), "{error}");
    }

    #[test]
    fn milliseconds_and_seconds_are_read() {
        let s = settings(&[
            ("EXAMPLES_SCHEDULE_MIN", "500ms"),
            ("EXAMPLES_SCHEDULE_MAX", "2s"),
        ])
        .unwrap();
        assert_eq!(s.min, Duration::from_millis(500));
        assert_eq!(s.max, Duration::from_secs(2));
    }
}
