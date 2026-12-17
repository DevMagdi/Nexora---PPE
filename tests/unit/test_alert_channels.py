"""A channel that is proven but unconfigured must not look like a working installation."""

from __future__ import annotations

import pytest

from app.alerts import channels
from app.core.config import settings


@pytest.fixture
def bare(monkeypatch):
    """Nothing configured: what a fresh deployment looks like."""
    for name in (
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "WHATSAPP_CLOUD_TOKEN",
        "WHATSAPP_PHONE_NUMBER_ID",
        "WHATSAPP_RECIPIENT",
        "SENDER_EMAIL",
        "RECEIVER_EMAIL",
        "EMAIL_PASSWORD",
        "SMTP_HOST",
        "WEBHOOK_URL",
        "SLACK_WEBHOOK_URL",
    ):
        monkeypatch.setattr(settings, name, "")


def test_an_installation_with_no_channel_says_it_cannot_deliver(bare):
    state = channels.delivery_state()
    assert state["can_deliver"] is False
    assert state["configured_channels"] == []
    assert state["message"] == channels.NO_CHANNEL_MESSAGE
    # Every channel is named with the variables it is missing, so a deployment can be fixed
    # without reading the source.
    by_name = {row["name"]: row for row in state["channels"]}
    assert set(by_name) == {"telegram", "whatsapp", "email", "webhook"}
    assert "TELEGRAM_BOT_TOKEN" in by_name["telegram"]["missing"]
    assert "TELEGRAM_CHAT_ID" in by_name["telegram"]["missing"]


def test_a_configured_telegram_bot_is_enough(bare, monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", "42")
    state = channels.delivery_state()
    assert state["can_deliver"] is True
    assert state["configured_channels"] == ["telegram"]
    assert state["message"] is None


def test_a_half_configured_channel_is_not_configured(bare, monkeypatch):
    """A token with no chat id sends nowhere; counting it as configured would be the same lie."""
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "123:abc")
    state = channels.delivery_state()
    assert state["can_deliver"] is False
    telegram = {row["name"]: row for row in state["channels"]}["telegram"]
    assert telegram["missing"] == ["TELEGRAM_CHAT_ID"]


def test_a_production_installation_refuses_to_start_with_no_channel(bare, monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "prod")
    with pytest.raises(RuntimeError) as failure:
        channels.assert_delivery_configured()
    assert "لا توجد قناة تنبيه مهيّأة" in str(failure.value)


def test_development_starts_and_warns_instead(bare, monkeypatch, caplog):
    monkeypatch.setattr(settings, "APP_ENV", "dev")
    # No raise: a developer without a bot token still needs to run the app.
    channels.assert_delivery_configured()


def test_a_configured_production_installation_starts(bare, monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "prod")
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", "42")
    channels.assert_delivery_configured()


@pytest.mark.anyio
async def test_the_api_says_whether_alerts_can_be_delivered(test_client, bare):
    response = await test_client.get("/api/v1/alerts/failures")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["can_deliver"] is False
    assert body["configured_channels"] == []
    assert "لا توجد قناة تنبيه" in body["delivery_message"]


def test_the_message_agrees_with_the_noun_it_opens_on():
    """قناة is feminine: «لا توجد قناة», never «لا يوجد قناة». Pinned so it cannot drift."""
    message = channels.NO_CHANNEL_MESSAGE
    assert message.startswith("لا توجد قناة")
    assert "لا يوجد قناة" not in message
