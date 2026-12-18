"""Which alert channels are configured, and whether an alert can reach a person at all.

A channel that is proven but unconfigured is worse than no channel: the dashboard looks healthy
and no alert reaches anyone on the floor. So the product answers the question out loud - can it
deliver anything - and refuses to start in production when the answer is no.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass

from app.core.config import settings

logger = logging.getLogger(__name__)

# Every way an alert can reach a supervisor. Order matters only for the message: the first
# configured channel is the one worth naming in a summary.
CHANNELS: tuple[str, ...] = ("telegram", "whatsapp", "email", "webhook")

# The Arabic name of every value alert_log.handler_type can carry. A row the screen cannot name
# is a row it renders as a Latin key under an Arabic sentence, so the backend that emits the key
# also names it, and a new handler cannot arrive unnamed.
CHANNEL_LABELS: dict[str, str] = {
    "telegram": "تلجرام",
    "whatsapp": "واتساب",
    "email": "البريد الإلكتروني",
    "webhook": "ويب هوك",
    "slack": "سلاك",
    # Not channels a person reads on a phone: they are where the alert was lost before a
    # channel was reached, and they appear beside the same Arabic reasons as the rest.
    "db": "قاعدة البيانات",
    "queue": "طابور التنبيهات",
    # The event was saved but its evidence frame was not: a full disk or a permissions mistake.
    "evidence": "صورة الدليل",
}


def channel_label(name: str) -> str:
    return CHANNEL_LABELS.get(name, name)


NO_CHANNEL_MESSAGE = (
    "لا توجد قناة تنبيه مهيّأة: التنبيهات لن تصل إلى أي شخص. "
    "اضبط بوت تلجرام (TELEGRAM_BOT_TOKEN وTELEGRAM_CHAT_ID) أو قناة أخرى قبل التشغيل. "
    "ولبيئة تطوير بلا قناة، صرّح APP_ENV=dev صراحةً."
)


def counted_channels(count: int, *, after_preposition: bool = False) -> str:
    """Arabic counts a channel too: one, the dual, three to ten, eleven and up.

    "2 قناة" is not Arabic, and a count of what protects a site is read by people who notice.
    The dual is the one form that changes with case: "قناتان" standing alone, "قناتين" after a
    preposition such as "عبر".
    """
    if count == 1:
        return "قناة واحدة"
    if count == 2:
        return "قناتين" if after_preposition else "قناتان"
    if 3 <= count <= 10:
        return f"{count} قنوات"
    return f"{count} قناة"


def channels_summary(configured: list[str]) -> str:
    """Where alerts actually go, said in one sentence a supervisor can act on."""
    names = [CHANNEL_LABELS.get(name, name) for name in configured]
    if not names:
        return NO_CHANNEL_MESSAGE
    joined = names[0] if len(names) == 1 else "، ".join(names[:-1]) + " و" + names[-1]
    counted = counted_channels(len(names), after_preposition=True)
    return f"التنبيهات تصل عبر {counted}: {joined}."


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
    # Strip each side before choosing: `(A or B).strip()` picks A whenever it is non-empty,
    # including a single space, and then strips it to nothing - so a whitespace WEBHOOK_URL beside
    # a working SLACK_WEBHOOK_URL read as "no channel" and stopped a correctly configured install.
    webhook_url = (settings.WEBHOOK_URL or "").strip()
    slack_url = (settings.SLACK_WEBHOOK_URL or "").strip()
    webhook_missing = () if (webhook_url or slack_url) else ("WEBHOOK_URL",)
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
        "summary": channels_summary(configured),
    }


def environment_is_declared_dev() -> bool:
    """Whether the operator said "dev", as opposed to the default reading that way.

    APP_ENV defaults to "dev", so `APP_ENV != "prod"` exempts the installation most likely to be
    silently unconfigured: the one where nobody set the variable at all. Only an APP_ENV that
    actually came from the environment or .env file counts as a declaration.
    """
    return settings.APP_ENV == "dev" and "APP_ENV" in settings.model_fields_set


def assert_delivery_configured() -> None:
    """Refuse to run an installation that cannot alert anybody.

    A plant that installs this and hears nothing assumes the site is safe. So the question is
    "is there a usable channel", asked in every environment, and it fails closed: only a declared
    development installation is exempt. Failing at startup is the only honest answer, and it is
    the one somebody will actually see.
    """
    state = delivery_state()
    if state["can_deliver"]:
        return
    if environment_is_declared_dev():
        return
    raise RuntimeError(NO_CHANNEL_MESSAGE)


def warn_if_no_channel(entry_point: str) -> None:
    """Say loudly that no alert can reach anybody, without refusing to work.

    The refusal belongs on the serving path. On the recovery path it is backwards: a backup, a
    password reset, the weight check and a migration are what an operator reaches for during the
    incident that broke the channel, so those tools warn and keep working.
    """
    state = delivery_state()
    if state["can_deliver"]:
        return
    message = f"{entry_point}: {NO_CHANNEL_MESSAGE}"
    logger.error(message)
    print(message, file=sys.stderr)


__all__ = [
    "CHANNELS",
    "CHANNEL_LABELS",
    "NO_CHANNEL_MESSAGE",
    "ChannelState",
    "assert_delivery_configured",
    "channel_label",
    "channel_states",
    "channels_summary",
    "counted_channels",
    "environment_is_declared_dev",
    "warn_if_no_channel",
    "delivery_state",
]
