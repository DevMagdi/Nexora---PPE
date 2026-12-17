"""WhatsApp alerts through the Meta Cloud API.

WhatsApp is where Egyptian supervisors actually are, so it is a real channel, not an
aspiration. It is also the only channel with a bill attached: the Cloud API needs a
WhatsApp Business account, a phone number and a Meta app, and the client pays for
conversations beyond the free tier. That is why Telegram stays the default and this is
a configured option.

Two things about the Cloud API shape matter and are easy to get wrong:

- media is not attached to a message; it is uploaded first, and the message then refers
  to the returned media id. A caption travels with the image message, not beside it.
- an unsolicited message may only be sent inside the 24-hour customer service window.
  A supervisor who has not written to the number in a day will not receive a free-form
  alert; Meta requires an approved template for that. A template name can be configured
  here, and when it is set the alert is sent as a template with the caption as its body
  parameter. Without one, delivery outside the window fails and the failure is recorded
  in alert_log rather than silently dropped.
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

_GRAPH = "https://graph.facebook.com"
_MAX_CAPTION = 1024
_MAX_BODY = 4096
_MAX_IMAGE_BYTES = 5 * 1024 * 1024

_shared_client: httpx.AsyncClient | None = None


def shared_client() -> httpx.AsyncClient:
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = httpx.AsyncClient(
            timeout=settings.WHATSAPP_TIMEOUT_SECONDS,
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
        )
    return _shared_client


async def aclose_shared_client() -> None:
    global _shared_client
    client, _shared_client = _shared_client, None
    if client is not None and not client.is_closed:
        await client.aclose()


def configured_recipients(raw: str | None = None) -> list[str]:
    value = settings.WHATSAPP_RECIPIENT if raw is None else raw
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def whatsapp_configured() -> bool:
    # Every half stripped and required: a blank token with a valid recipient is not a channel, and
    # a predicate that says otherwise is the lie the startup check exists to prevent.
    return bool(
        settings.WHATSAPP_CLOUD_TOKEN.strip()
        and settings.WHATSAPP_PHONE_NUMBER_ID.strip()
        and configured_recipients()
    )


class WhatsAppCloudHandler(AlertHandler):
    handler_type = "whatsapp"

    def __init__(
        self,
        token: str | None = None,
        phone_number_id: str | None = None,
        recipients: list[str] | None = None,
        frames_dir: str | None = None,
        api_version: str | None = None,
        template_name: str | None = None,
        template_language: str | None = None,
    ) -> None:
        self._token = settings.WHATSAPP_CLOUD_TOKEN if token is None else token
        self._phone_id = (
            settings.WHATSAPP_PHONE_NUMBER_ID if phone_number_id is None else phone_number_id
        )
        self._recipients = configured_recipients() if recipients is None else list(recipients)
        self.frames_dir = settings.FRAMES_DIR if frames_dir is None else frames_dir
        self._version = api_version or settings.WHATSAPP_API_VERSION
        self._template = settings.WHATSAPP_TEMPLATE_NAME if template_name is None else template_name
        self._language = template_language or settings.WHATSAPP_TEMPLATE_LANGUAGE

    # -- plumbing ---------------------------------------------------------

    def _base(self) -> str:
        return f"{_GRAPH}/{self._version}"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def _resolve_frame(self, frame_path: str | None) -> str | None:
        if not frame_path:
            return None
        cleaned = frame_path.replace("\\", "/").lstrip("/")
        if os.path.isabs(cleaned):
            return cleaned
        return os.path.join(self.frames_dir, cleaned)

    async def _upload_image(self, frame_path: str) -> str | None:
        if not os.path.isfile(frame_path):
            return None
        if os.path.getsize(frame_path) > _MAX_IMAGE_BYTES:
            logger.warning("Evidence frame too large for WhatsApp; sending text only")
            return None
        with open(frame_path, "rb") as handle:
            payload = handle.read()
        response = await shared_client().post(
            f"{self._base()}/{self._phone_id}/media",
            headers=self._headers(),
            data={"messaging_product": "whatsapp", "type": "image/jpeg"},
            files={"file": (os.path.basename(frame_path), payload, "image/jpeg")},
        )
        if response.status_code >= 400:
            # The body can echo the request; the status is the safe diagnostic.
            logger.error("WhatsApp media upload rejected (HTTP %d)", response.status_code)
            return None
        return str(response.json().get("id") or "") or None

    async def _send(self, to: str, body: dict) -> bool:
        response = await shared_client().post(
            f"{self._base()}/{self._phone_id}/messages",
            headers=self._headers(),
            json={"messaging_product": "whatsapp", "to": to, **body},
        )
        if response.status_code >= 400:
            logger.error("WhatsApp message rejected (HTTP %d)", response.status_code)
            return False
        return True

    async def _deliver(self, text: str, frame_path: str | None) -> bool:
        if not self._token or not self._phone_id or not self._recipients:
            logger.warning("WhatsApp not configured (token/number/recipient missing)")
            return False
        media_id = await self._upload_image(frame_path) if frame_path else None
        delivered = True
        for recipient in self._recipients:
            try:
                if self._template:
                    sent = await self._send(
                        recipient,
                        {
                            "type": "template",
                            "template": {
                                "name": self._template,
                                "language": {"code": self._language},
                                "components": [
                                    {
                                        "type": "body",
                                        "parameters": [{"type": "text", "text": text[:1024]}],
                                    }
                                ],
                            },
                        },
                    )
                elif media_id:
                    sent = await self._send(
                        recipient,
                        {
                            "type": "image",
                            "image": {"id": media_id, "caption": text[:_MAX_CAPTION]},
                        },
                    )
                else:
                    sent = await self._send(
                        recipient, {"type": "text", "text": {"body": text[:_MAX_BODY]}}
                    )
            except Exception as exc:
                logger.error("WhatsApp alert failed (%s)", type(exc).__name__)
                sent = False
            delivered = delivered and sent
        return delivered

    # -- channels ---------------------------------------------------------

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


__all__ = [
    "WhatsAppCloudHandler",
    "aclose_shared_client",
    "configured_recipients",
    "shared_client",
    "whatsapp_configured",
]
