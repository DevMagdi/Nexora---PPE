"""Telegram alerts: the supervisor's phone, on a channel that costs nothing to start.

Nobody on a plant floor watches a dashboard. A Telegram bot is free, needs no business
account, no per-message fee and no phone number of its own, and it reaches a supervisor
in a group or in a private chat with a photo of the evidence frame attached. WhatsApp
would reach more people in Egypt, but it needs a Business API account that the client
pays for, so it stays an optional configured channel rather than the default.

The bot token is a secret: it is never logged, and a failure is reported by exception
type or HTTP status only.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

import httpx

from app.alerts.arabic import render_health_message, render_violation_message
from app.alerts.base import AlertHandler
from app.core.config import settings
from app.core.logging import get_logger
from app.core.violation_checker import ViolationEvent

logger = get_logger(__name__)

_TELEGRAM_API = "https://api.telegram.org"
# Bot API limits: a message body is 4096 characters, a photo caption 1024.
_MAX_MESSAGE = 4096
_MAX_CAPTION = 1024
_MAX_PHOTO_BYTES = 10 * 1024 * 1024

_shared_client: httpx.AsyncClient | None = None


def shared_client() -> httpx.AsyncClient:
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = httpx.AsyncClient(
            timeout=settings.TELEGRAM_TIMEOUT_SECONDS,
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
        )
    return _shared_client


async def aclose_shared_client() -> None:
    global _shared_client
    client, _shared_client = _shared_client, None
    if client is not None and not client.is_closed:
        await client.aclose()


def configured_chat_ids(raw: str | None = None) -> list[str]:
    """One supervisor, a supervisor group, or several: comma separated chat ids."""
    value = settings.TELEGRAM_CHAT_ID if raw is None else raw
    return [item.strip() for item in (value or "").split(",") if item.strip()]


class TelegramHandler(AlertHandler):
    handler_type = "telegram"

    def __init__(
        self,
        token: str | None = None,
        chat_ids: list[str] | None = None,
        timeout: float | None = None,
        frames_dir: str | None = None,
    ) -> None:
        self._token = settings.TELEGRAM_BOT_TOKEN if token is None else token
        self._chat_ids = configured_chat_ids() if chat_ids is None else chat_ids
        self.timeout = settings.TELEGRAM_TIMEOUT_SECONDS if timeout is None else timeout
        self.frames_dir = settings.FRAMES_DIR if frames_dir is None else frames_dir

    def _url(self, method: str) -> str:
        return f"{_TELEGRAM_API}/bot{self._token}/{method}"

    async def _post(self, method: str, **kwargs) -> bool:
        response = await shared_client().post(self._url(method), timeout=self.timeout, **kwargs)
        if response.status_code >= 400:
            # The response body can echo the request; the status is the diagnostic that
            # is safe to keep.
            logger.error("Telegram %s rejected (HTTP %d)", method, response.status_code)
            return False
        return True

    async def _message(self, chat_id: str, text: str) -> bool:
        return await self._post(
            "sendMessage",
            json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
        )

    async def _photo(self, chat_id: str, text: str, frame_path: str | None) -> bool:
        if not frame_path or not os.path.isfile(frame_path):
            return False
        if os.path.getsize(frame_path) > _MAX_PHOTO_BYTES:
            logger.warning("Evidence frame too large for Telegram photo; sending text only")
            return False
        with open(frame_path, "rb") as handle:
            payload = handle.read()
        return await self._post(
            "sendPhoto",
            data={"chat_id": chat_id, "caption": text[:_MAX_CAPTION]},
            files={"photo": (os.path.basename(frame_path), payload, "image/jpeg")},
        )

    def _resolve_frame(self, frame_path: str | None) -> str | None:
        if not frame_path:
            return None
        cleaned = frame_path.replace("\\", "/").lstrip("/")
        if os.path.isabs(cleaned):
            return cleaned
        return os.path.join(self.frames_dir, cleaned)

    async def _deliver(self, text: str, frame_path: str | None) -> bool:
        if not self._token or not self._chat_ids:
            logger.warning("Telegram not configured (token/chat id missing), skipping alert")
            return False
        text = text[:_MAX_MESSAGE]
        delivered = True
        for chat_id in self._chat_ids:
            try:
                sent = await self._photo(chat_id, text, frame_path)
                if not sent:
                    sent = await self._message(chat_id, text)
            except Exception as exc:  # network failure must not kill the alert worker
                logger.error("Telegram alert failed (%s)", type(exc).__name__)
                sent = False
            delivered = delivered and sent
        return delivered

    async def send(self, violation: ViolationEvent) -> bool:
        from app.db.repository import camera_label

        camera_name, site_name = await camera_label(violation.camera_id)
        text = render_violation_message(
            violation_type=violation.violation_type,
            camera_name=camera_name,
            site_name=site_name,
            zone=violation.zone,
            occurred_at=violation.occurred_at or datetime.now(UTC),
            confidence=violation.confidence,
            violation_id=violation.violation_id,
            anchored=getattr(violation, "anchored", True),
        )
        return await self._deliver(text, self._resolve_frame(violation.frame_path))

    async def send_health(
        self,
        *,
        camera_id: int,
        kind: str,
        detail: str | None,
        occurred_at: datetime | None = None,
    ) -> bool:
        from app.db.repository import camera_label

        camera_name, site_name = await camera_label(camera_id)
        text = render_health_message(
            kind=kind,
            camera_name=camera_name,
            site_name=site_name,
            detail=detail,
            occurred_at=occurred_at or datetime.now(UTC),
        )
        return await self._deliver(text, None)


def telegram_configured() -> bool:
    # Stripped, not merely truthy: a token of one space is a token the Bot API rejects, and a
    # predicate that counts it makes the startup check pass on an installation that cannot alert
    # anybody. Both halves are required, and neither may be blank.
    return bool(settings.TELEGRAM_BOT_TOKEN.strip() and configured_chat_ids())


__all__ = [
    "TelegramHandler",
    "aclose_shared_client",
    "configured_chat_ids",
    "shared_client",
    "telegram_configured",
]
