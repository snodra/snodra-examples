//! example-b, the Rust example service of the Snodra examples, on the `snodra-messaging` crate: the shout toy
//! (`texts.rs`), the banner saga with the partner (`banner.rs`, `partner.rs`), the order story's stock (`stock.rs`,
//! `story_messages.rs`) with its restock saga (`restock.rs`) and the order facts (`facts.rs`), its share of the shared
//! queries (`shared.rs`), the toy and story events it sees (`events.rs`) and the audit (`audit.rs`), with the HTTP API
//! every example service serves (`http.rs`, `ring.rs`) and the built-in schedule that calls it (`schedule.rs`). Kafka is its event
//! store and carries the partner topic; PostgreSQL, through the SQL store add-on, its message store (the outbox, the
//! processed events, the dead letters, the processor control, the external calls and the saga).

mod audit;
mod banner;
mod events;
mod facts;
mod http;
mod messages;
mod partner;
mod restock;
mod ring;
mod schedule;
mod settings;
mod shared;
mod stock;
mod story_messages;
mod telemetry;
mod texts;

use std::error::Error;
use std::io::IsTerminal;
use std::sync::Arc;
use std::time::Duration;

use snodra_messaging::{Config, SnodraMessaging};
use snodra_messaging_kafka::{ExternalSource, KafkaConfig, KafkaEventStore, KafkaExternalSource};
use snodra_messaging_sqlx::{SqlxSettings, SqlxStore};
use sqlx::postgres::PgPoolOptions;

use crate::audit::Audit;
use crate::banner::BannerOutcomes;
use crate::events::EventsSeen;
use crate::http::AppState;
use crate::schedule::{Schedule, ScheduleSettings};
use crate::settings::Settings;
use crate::shared::Counters;
use crate::stock::Stock;

/// The connections of the message store's pool: the transactions that can be open together (handlers, processors,
/// the saga runtime) plus the store's own calls.
const POOL_SIZE: u32 = 20;

#[tokio::main]
async fn main() -> Result<(), Box<dyn Error>> {
    // The schedule's settings first: a wrong value stops the service with one line, `<VARIABLE>: <what is wrong>`.
    let schedule_settings = match ScheduleSettings::from_env() {
        Ok(settings) => settings,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    };
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        // Colours on a terminal only, not in a container's log.
        .with_ansi(std::io::stdout().is_terminal())
        .init();

    let config = Config::from_env()?;
    let settings = Arc::new(Settings::from_env(&config.service_name)?);
    // GET /info reports it: every command and query through a hub, the service's own types' too.
    let through_hub = config.hub_always_route_through_hub;
    // Before the builder: the library records on the global meter provider as it is then.
    let otlp_endpoint = std::env::var("SNODRA_OTLP_ENDPOINT")
        .ok()
        .filter(|v| !v.trim().is_empty());
    let _metrics = telemetry::init_metrics(&config, otlp_endpoint.as_deref())?;

    // The message store: the service's own PostgreSQL database; `start()` applies its schema.
    let pool = PgPoolOptions::new()
        .max_connections(POOL_SIZE)
        .connect(&settings.database_url)
        .await?;
    let store = SqlxStore::postgres(pool).with_settings(SqlxSettings::from_env()?);
    // The event store: Kafka, which also carries the partner topic.
    let kafka = KafkaConfig::from_env()?;
    let partner_topic = KafkaExternalSource::new(
        partner::SOURCE,
        ExternalSource::new(&settings.partner.topic),
        &settings.service,
        &kafka.bootstrap_servers,
    )?;
    let events_store = KafkaEventStore::new(kafka)?;
    let partner_client = partner::Partner::new(&settings.partner)?;

    let counters = Arc::new(Counters::new(&settings.service, &settings.instance));
    let seen = EventsSeen::default();
    let audit = Audit::default();
    let outcomes = BannerOutcomes::default();

    let builder = SnodraMessaging::builder(config)
        .await?
        .store(Arc::new(store))
        .event_store(Arc::new(events_store));
    // The stock emits its changes to the `stock.WatchStockLevel` subscriptions this instance serves.
    let stock = Stock::with_emitter(builder.emitter());
    let builder = texts::register(builder);
    let builder = shared::register(builder, &settings.service, &settings.instance, &counters);
    let builder = events::register(builder, &seen, &stock);
    let builder = audit::register(builder, &audit);
    let builder = banner::register(builder, &outcomes);
    let builder = partner::register(builder, &partner_client, partner_topic);
    let builder = stock::register(builder, &stock);
    let builder = restock::register(builder, &stock, &partner_client);
    let builder = facts::register(builder, &settings.service, &settings.instance, &stock);
    let app = Arc::new(builder.start().await?);

    let listener = tokio::net::TcpListener::bind(("0.0.0.0", settings.port)).await?;
    let state = AppState {
        settings: Arc::clone(&settings),
        app: Arc::clone(&app),
        through_hub,
        counters,
        seen,
        audit,
        outcomes,
        schedule: Arc::new(Schedule::new(schedule_settings)),
    };
    let router = http::router(state.clone());
    // The built-in schedule: it waits for the hub's confirmation of the registration itself.
    let schedule = tokio::spawn(schedule::run(state));
    tracing::info!("HTTP on port {}", settings.port);
    let server = tokio::spawn(async move {
        if let Err(e) = axum::serve(listener, router)
            .with_graceful_shutdown(shutdown_signal())
            .await
        {
            tracing::error!("the HTTP server failed: {e}");
        }
    });

    if !app.await_hub(Duration::from_secs(30)).await {
        tracing::warn!(
            "no hub confirmed the registration within 30 s; still trying in the background"
        );
    }
    server.await?;
    tracing::info!("shutting down");
    // Before the app shuts down: the round in flight is dropped, nothing is logged for it.
    schedule.abort();
    let _ = schedule.await;
    // The router, and with it every clone of the app, is gone once the server has stopped.
    match Arc::try_unwrap(app) {
        Ok(app) => app.shutdown().await,
        Err(_) => tracing::warn!("the app is still shared; leaving without its shutdown"),
    }
    Ok(())
}

/// Ctrl-C or SIGTERM.
async fn shutdown_signal() {
    let ctrl_c = tokio::signal::ctrl_c();
    #[cfg(unix)]
    {
        let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
            .expect("SIGTERM handler");
        tokio::select! {
            _ = ctrl_c => {}
            _ = term.recv() => {}
        }
    }
    #[cfg(not(unix))]
    {
        let _ = ctrl_c.await;
    }
}
