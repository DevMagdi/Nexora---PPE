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


def test_a_blank_token_is_not_a_configured_channel(bare, monkeypatch):
    """The class of bug a green suite loves: truthy is not configured."""
    from app.alerts.telegram_handler import telegram_configured
    from app.alerts.whatsapp_handler import whatsapp_configured

    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", "42")
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "   ")
    assert telegram_configured() is False
    assert channels.delivery_state()["can_deliver"] is False

    monkeypatch.setattr(settings, "WHATSAPP_RECIPIENT", "201234567890")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "1234")
    monkeypatch.setattr(settings, "WHATSAPP_CLOUD_TOKEN", " ")
    assert whatsapp_configured() is False
    assert channels.delivery_state()["can_deliver"] is False

    monkeypatch.setattr(settings, "WHATSAPP_CLOUD_TOKEN", "token")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "  ")
    assert whatsapp_configured() is False
    assert channels.delivery_state()["can_deliver"] is False

    # A real pair on either channel counts, and the two agree.
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "1234")
    assert whatsapp_configured() is True
    assert channels.delivery_state()["can_deliver"] is True


def test_the_startup_check_and_the_handlers_never_disagree(bare, monkeypatch):
    """One question, one answer: whatever the handlers think, the check must think the same."""
    from app.alerts.email_handler import EmailHandler  # noqa: F401
    from app.alerts.telegram_handler import telegram_configured
    from app.alerts.whatsapp_handler import whatsapp_configured

    cases = [
        {},
        {"TELEGRAM_BOT_TOKEN": " ", "TELEGRAM_CHAT_ID": "42"},
        {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": " "},
        {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "42"},
        {"WHATSAPP_CLOUD_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "1", "WHATSAPP_RECIPIENT": " "},
        {"WHATSAPP_CLOUD_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "1", "WHATSAPP_RECIPIENT": "2"},
        {"WEBHOOK_URL": " "},
        {"WEBHOOK_URL": "https://example.test/hook"},
    ]
    for case in cases:
        for name, value in case.items():
            monkeypatch.setattr(settings, name, value)
        email_says = all(
            value.strip()
            for value in (
                settings.SENDER_EMAIL,
                settings.RECEIVER_EMAIL,
                settings.EMAIL_PASSWORD,
                settings.SMTP_HOST,
            )
        )
        webhook_says = bool(settings.WEBHOOK_URL.strip() or settings.SLACK_WEBHOOK_URL.strip())
        handler_says = telegram_configured() or whatsapp_configured() or email_says or webhook_says
        assert handler_says == channels.delivery_state()["can_deliver"], case
        for name in case:
            monkeypatch.setattr(settings, name, "")


def test_a_counted_channel_follows_the_arabic_numbers():
    """ "2 قناة" is not Arabic. One, the dual, three to ten, then the singular again."""
    from app.alerts.channels import counted_channels

    assert counted_channels(1) == "قناة واحدة"
    assert counted_channels(2) == "قناتان"
    assert counted_channels(3) == "3 قنوات"
    assert counted_channels(10) == "10 قنوات"
    assert counted_channels(11) == "11 قناة"
    assert counted_channels(12) == "12 قناة"
    # The dual is the form that changes after a preposition.
    assert counted_channels(2, after_preposition=True) == "قناتين"


def test_the_summary_says_where_alerts_go_and_never_shows_a_bare_number():
    from app.alerts.channels import channels_summary

    assert channels_summary([]).startswith("لا توجد قناة تنبيه")
    assert channels_summary(["telegram"]) == "التنبيهات تصل عبر قناة واحدة: تلجرام."
    assert channels_summary(["telegram", "whatsapp"]) == (
        "التنبيهات تصل عبر قناتين: تلجرام وواتساب."
    )
