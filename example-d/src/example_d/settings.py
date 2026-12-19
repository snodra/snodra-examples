"""The service's own settings, from the environment. The library reads its ``SNODRA_*`` variables itself
(``snodra.Settings.from_env``) and the Kafka add-on ``SNODRA_KAFKA_BOOTSTRAP_SERVERS`` (``KafkaConfig.from_env``); the
MongoDB store is built from the two variables below, with example-d's own defaults.

| Variable | Default | Meaning |
|---|---|---|
| SNODRA_SERVICE_NAME | example-d | the service's name (the library reads it too) |
| SERVER_PORT | 8094 | the HTTP port (8080 in the image) |
| HOSTNAME | local | this instance's host name, the ``instance`` it writes |
| EXAMPLES_NEIGHBOUR | example-e | the next service in the ring, one of the other four |
| SNODRA_STORE_MONGO_URI | mongodb://localhost:27017/?replicaSet=rs0 | MongoDB, the message store (a replica set) |
| SNODRA_STORE_MONGO_DATABASE | example-d | the service's database |
| PARTNER_URL | http://localhost:8095 | where fake-partner, the carrier, is (a trailing ``/`` is dropped) |
| PARTNER_WEBHOOK_SECRET | dev-only-partner-webhook-secret | the shared webhook secret: a dev-only value, not a secret |
| PARTNER_REPLY_WEBHOOK | http://localhost:<SERVER_PORT>/partner/webhook | the service's own webhook, with every job |
| PARTNER_TOPIC | partner.example-d.events | this service's reply topic, sent with every job |
| SNODRA_OTLP_ENDPOINT | none | the OTLP/gRPC endpoint of the metrics; none: no metrics |
| OTEL_METRIC_EXPORT_INTERVAL | 60000 | how often the metrics are exported, in milliseconds (read by OpenTelemetry) |
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass

NEIGHBOURS = ("example-a", "example-b", "example-c", "example-e")
"""The services example-d may send its ring calls to: every other one."""


@dataclass(frozen=True)
class Settings:
    service: str
    instance: str
    port: int
    neighbour: str
    mongo_uri: str
    mongo_database: str
    otlp_endpoint: str | None
    partner_url: str
    partner_webhook_secret: str
    partner_reply_webhook: str
    partner_topic: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> "Settings":
        """The settings from ``environ``; a blank variable counts as unset. A port that is not one, or a neighbour
        outside the ring, is a ``ValueError`` naming the variable."""

        def value(name: str, fallback: str) -> str:
            return (environ.get(name) or "").strip() or fallback

        try:
            port = int(value("SERVER_PORT", "8094"))
        except ValueError:
            port = 0
        if not 1 <= port <= 65535:
            raise ValueError(f"SERVER_PORT: {environ.get('SERVER_PORT')!r} is not a port")
        neighbour = value("EXAMPLES_NEIGHBOUR", "example-e")
        if neighbour not in NEIGHBOURS:
            raise ValueError(
                f"EXAMPLES_NEIGHBOUR: {neighbour!r} is not one of {', '.join(NEIGHBOURS)} "
                "(example-d is not its own neighbour)"
            )
        return cls(
            service=value("SNODRA_SERVICE_NAME", "example-d"),
            instance=value("HOSTNAME", "local"),
            port=port,
            neighbour=neighbour,
            mongo_uri=value("SNODRA_STORE_MONGO_URI", "mongodb://localhost:27017/?replicaSet=rs0"),
            mongo_database=value("SNODRA_STORE_MONGO_DATABASE", "example-d"),
            otlp_endpoint=value("SNODRA_OTLP_ENDPOINT", "") or None,
            partner_url=value("PARTNER_URL", "http://localhost:8095").rstrip("/"),
            partner_webhook_secret=value("PARTNER_WEBHOOK_SECRET", "dev-only-partner-webhook-secret"),
            partner_reply_webhook=value("PARTNER_REPLY_WEBHOOK", f"http://localhost:{port}/partner/webhook").rstrip(
                "/"
            ),
            partner_topic=value("PARTNER_TOPIC", "partner.example-d.events"),
        )
