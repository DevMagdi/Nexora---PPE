"""Which alert channels are configured, and whether an alert can reach a person at all.

A channel that is proven but unconfigured is worse than no channel: the dashboard looks healthy
and no alert reaches anyone on the floor. So the product answers the question out loud - can it
deliver anything - and refuses to start in production when the answer is no.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import settings

# Every way an alert can reach a supervisor. Order matters only for the message: the first
# configured channel is the one worth naming in a summary.
CHANNELS: tuple[str, ...] = ("telegram", "whatsapp", "email", "webhook")

NO_CHANNEL_MESSAGE = (
    "لا توجد قناة تنبيه مهيّأة: التنبيهات لن تصل إلى أي شخص. "
    "اضبط بوت تلجرام (TELEGRAM_BOT_TOKEN وTELEGRAM_CHAT_ID) أو قناة أخرى قبل التشغيل."
)


@dataclass(frozen=True)
class ChannelState:
    name: str
    configured: bool
    missing: tuple[str, ...]


def channel_states() -> list[ChannelState]:
    telegram_missing = tuple(
        name
        for name, value in (
            ("TELEGRAM_BOT_TOKEN", settings.TELEGRAM_BOT_TOKEN),
            ("TELEGRAM_CHAT_ID", settings.TELEGRAM_CHAT_ID),
        )
        if not value.strip()
    )
    whatsapp_missing = tuple(
        name
        for name, value in (
            ("WHATSAPP_PHONE_NUMBER_ID", settings.WHATSAPP_PHONE_NUMBER_ID),
            ("WHATSAPP_RECIPIENT", settings.WHATSAPP_RECIPIENT),
            ("WHATSAPP_CLOUD_TOKEN", settings.WHATSAPP_CLOUD_TOKEN),
        )
        if not value.strip()
    )
    email_missing = tuple(
        name
        for name, value in (
            ("SENDER_EMAIL", settings.SENDER_EMAIL),
            ("RECEIVER_EMAIL", settings.RECEIVER_EMAIL),
            ("SMTP_HOST", settings.SMTP_HOST),
            ("EMAIL_PASSWORD", settings.EMAIL_PASSWORD),
        )
        if not value.strip()
    )
    webhook_missing = (
        () if (settings.WEBHOOK_URL or settings.SLACK_WEBHOOK_URL).strip() else ("WEBHOOK_URL",)
    )
    return [
        ChannelState("telegram", not telegram_missing, telegram_missing),
        ChannelState("whatsapp", not whatsapp_missing, whatsapp_missing),
        ChannelState("email", not email_missing, email_missing),
        ChannelState("webhook", not webhook_missing, webhook_missing),
    ]


def delivery_state() -> dict:
    states = channel_states()
    configured = [state.name for state in states if state.configured]
    return {
        "can_deliver": bool(configured),
        "configured_channels": configured,
        "channels": [
            {"name": state.name, "configured": state.configured, "missing": list(state.missing)}
            for state in states
        ],
        "message": None if configured else NO_CHANNEL_MESSAGE,
    }


def assert_delivery_configured() -> None:
    """Refuse to run a production installation that cannot alert anybody.

    A plant that installs this and hears nothing assumes the site is safe. Failing at startup is
    the only honest answer, and it is the one somebody will actually see.
    """
    state = delivery_state()
    if state["can_deliver"]:
        return
    if settings.APP_ENV == "prod":
        raise RuntimeError(NO_CHANNEL_MESSAGE)


__all__ = [
    "CHANNELS",
    "NO_CHANNEL_MESSAGE",
    "ChannelState",
    "assert_delivery_configured",
    "channel_states",
    "delivery_state",
]
