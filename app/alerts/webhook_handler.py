from __future__ import annotations

from datetime import UTC, datetime

import httpx

from app.alerts.base import AlertHandler
from app.core.config import settings
from app.core.logging import get_logger
from app.core.violation_checker import ViolationEvent

logger = get_logger(__name__)

_shared_client: httpx.AsyncClient | None = None


def shared_client() -> httpx.AsyncClient:
    """One pooled client for every webhook alert.

    A fresh client per alert meant a new TCP handshake, a new TLS handshake and a new
    connection pool for every violation, on a site that can produce hundreds an hour.
    """
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = httpx.AsyncClient(
            timeout=settings.WEBHOOK_TIMEOUT_SECONDS,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )
    return _shared_client


async def aclose_shared_client() -> None:
    """Close the pooled client on shutdown so its sockets do not outlive the app."""
    global _shared_client
    client, _shared_client = _shared_client, None
    if client is not None and not client.is_closed:
        await client.aclose()


def _looks_like_a_page(response: httpx.Response) -> bool:
    """Whether a 2xx body is an HTML document rather than an acknowledgement.

    Not a delivery decision: a 2xx is the receiver's word that it took the alert, and a
    receiver that answers with a receipt page did take it. It is what a person debugging a
    broken integration needs to see, so the shape is recorded in the log.
    """
    body = (response.text or "").lstrip("\ufeff \t\r\n")[:200].lower()
    return "<html" in body or body.startswith("<!doctype html") or body.startswith("<?xml")


class WebhookHandler(AlertHandler):
    handler_type = "webhook"

    def __init__(self, url: str, timeout: float = settings.WEBHOOK_TIMEOUT_SECONDS) -> None:
        self.url = url
        self.timeout = timeout

    async def send(self, violation: ViolationEvent) -> bool:
        payload = {
            "violation_id": getattr(violation, "violation_id", None),
            "camera_id": violation.camera_id,
            "violation_type": violation.violation_type,
            "confidence": round(violation.confidence, 4),
            # The moment the evidence frame was captured, not the moment the POST left: a
            # receiver that stamps its own arrival time cannot tell a retry from a new event.
            "timestamp": (getattr(violation, "occurred_at", None) or datetime.now(UTC)).isoformat(),
            # The area the worker stood in. Without it a receiver can only say "camera 4",
            # which is the question a supervisor's radio call has to answer next.
            "zone": getattr(violation, "zone", None),
            "anchored": getattr(violation, "anchored", True),
            "frame_path": violation.frame_path,
            # Present when the event is real but something about it could not be done, such as
            # an evidence frame that could not be written. Absent on a normal alert.
            "reason": getattr(violation, "reason", None),
        }
        try:
            resp = await shared_client().post(self.url, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            # A 2xx is the receiver's word that it took the alert, and this handler must not
            # send a delivered alert again: an enterprise intake page, a proxy that accepted
            # the POST or a ticketing connector that returns a receipt all did receive it.
            # What the body looked like still matters when an integration is broken, so an
            # HTML answer is logged with its shape instead of being turned into six retries.
            if _looks_like_a_page(resp):
                logger.warning(
                    "Webhook answered %d with an HTML page (%s, %d bytes); counted as delivered",
                    resp.status_code,
                    resp.headers.get("content-type", "unknown"),
                    len(resp.content or b""),
                )
            logger.info("Webhook alert sent")
            return True
        except Exception as exc:
            # Exception strings may embed secret webhook URLs or signed query values.
            logger.error("Webhook alert failed (%s)", type(exc).__name__)
            return False


class SlackWebhookHandler(AlertHandler):
    handler_type = "slack"

    def __init__(self, url: str, timeout: float = settings.WEBHOOK_TIMEOUT_SECONDS) -> None:
        self.url = url
        self.timeout = timeout

    async def send(self, violation: ViolationEvent) -> bool:
        payload = {
            "text": (
                f":rotating_light: *MANTIQ PPE Violation Alert*\n"
                f"• *Camera:* #{violation.camera_id}\n"
                f"• *Type:* `{violation.violation_type}`\n"
                f"• *Confidence:* `{violation.confidence:.0%}`"
            )
        }
        try:
            resp = await shared_client().post(self.url, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            logger.info("Slack alert sent for camera %d", violation.camera_id)
            return True
        except Exception as exc:
            logger.error("Slack webhook alert failed (%s)", type(exc).__name__)
            return False
