"""The service's own settings (example_d.settings)."""

import pytest

from example_d.settings import Settings


def test_the_defaults() -> None:
    settings = Settings.from_env({})
    assert settings.service == "example-d"
    assert settings.instance == "local"
    assert settings.port == 8094
    assert settings.neighbour == "example-a"
    assert settings.mongo_uri == "mongodb://localhost:27017/?replicaSet=rs0"
    assert settings.mongo_database == "example-d"
    assert settings.hub_http_urls == ("http://localhost:7001",)
    assert settings.hub_token_file is None
    assert settings.otlp_endpoint is None
    assert settings.partner_url == "http://localhost:8095"
    assert settings.partner_webhook_secret == "dev-only-partner-webhook-secret"
    assert settings.partner_reply_webhook == "http://localhost:8094/partner/webhook"
    assert settings.partner_topic == "partner.example-d.events"


def test_the_environment_wins_and_blank_is_unset() -> None:
    settings = Settings.from_env(
        {
            "SNODRA_SERVICE_NAME": "example-d",
            "HOSTNAME": "abc123",
            "SERVER_PORT": "8080",
            "EXAMPLES_NEIGHBOUR": "example-b",
            "SNODRA_STORE_MONGO_URI": "mongodb://mongodb:27017/?replicaSet=rs0",
            "SNODRA_STORE_MONGO_DATABASE": " ",
            "HUB_HTTP_URL": "http://hub:7001/, http://hub-2:7001",
            "HUB_WRITE_TOKEN_FILE": "/run/secrets/token",
            "SNODRA_OTLP_ENDPOINT": "http://otel-lgtm:4317",
            "PARTNER_URL": "http://fake-partner:8080/",
            "PARTNER_WEBHOOK_SECRET": "another-shared-secret",
            "PARTNER_REPLY_WEBHOOK": "http://example-d:8080/partner/webhook/",
            "PARTNER_TOPIC": " partner.example-d.other ",
        }
    )
    assert settings.instance == "abc123"
    assert settings.port == 8080
    assert settings.neighbour == "example-b"
    assert settings.mongo_uri == "mongodb://mongodb:27017/?replicaSet=rs0"
    assert settings.mongo_database == "example-d"
    assert settings.hub_http_urls == ("http://hub:7001", "http://hub-2:7001")
    assert settings.hub_token_file == "/run/secrets/token"
    assert settings.otlp_endpoint == "http://otel-lgtm:4317"
    assert settings.partner_url == "http://fake-partner:8080"
    assert settings.partner_webhook_secret == "another-shared-secret"
    assert settings.partner_reply_webhook == "http://example-d:8080/partner/webhook"
    assert settings.partner_topic == "partner.example-d.other"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SERVER_PORT", "eighty"),
        ("SERVER_PORT", "0"),
        ("EXAMPLES_NEIGHBOUR", "example-e"),
        ("EXAMPLES_NEIGHBOUR", "example-d"),
    ],
)
def test_a_wrong_setting_is_refused(name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name):
        Settings.from_env({name: value})
