from __future__ import annotations

import os
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import aiosmtplib

from app.alerts.base import AlertHandler
from app.core.config import settings
from app.core.logging import get_logger
from app.core.violation_checker import ViolationEvent

logger = get_logger(__name__)


class EmailHandler(AlertHandler):
    handler_type = "email"

    def _resolve_frame_path(self, frame_path: str) -> str:
        """
        violation.frame_path عندنا غالبًا بيكون relative مثل:
          camera_1/violation_123.jpg

        هنا بنحوّله لمسار كامل داخل FRAMES_DIR.
        ولو هو أصلًا absolute بنسيبه زي ما هو.
        """
        if not frame_path:
            return ""

        frame_path = frame_path.replace("\\", "/").lstrip("/")

        if os.path.isabs(frame_path):
            return frame_path

        return os.path.join(settings.FRAMES_DIR, frame_path)

    @staticmethod
    def _tls_settings() -> dict:
        """How to start TLS with this relay, from one setting with three explicit modes.

        start_tls was hardcoded to True, so a plain internal relay could never receive an
        alert and the failure surfaced as a generic send error. The same policy is
        hardcoded in the sibling product in the opposite direction, where TLS is never
        started at all: both are one mistake, a transport decision made in code instead of
        configured and named where an operator can see it.
        """
        mode = settings.SMTP_TLS_MODE
        if mode == "ssl":
            return {"use_tls": True}
        if mode == "plain":
            logger.warning(
                "SMTP_TLS_MODE=plain: alert email to %s travels in clear text",
                settings.SMTP_HOST,
            )
            return {"start_tls": False, "use_tls": False}
        return {"start_tls": True}

    async def send(self, violation: ViolationEvent) -> bool:
        # The same predicate the startup check uses, in the same shape: every field stripped, all
        # of them required. A field holding a single space is not configured here either.
        sender = (settings.SENDER_EMAIL or "").strip()
        receiver = (settings.RECEIVER_EMAIL or "").strip()
        password = (settings.EMAIL_PASSWORD or "").strip()
        host = (settings.SMTP_HOST or "").strip()
        if not (sender and receiver and password and host):
            logger.warning(
                "Email not configured (sender/receiver/password/host missing), skipping alert"
            )
            return False

        message = MIMEMultipart()
        message["From"] = sender
        message["To"] = receiver
        message["Subject"] = (
            f"MANTIQ PPE Alert: {violation.violation_type} on Camera {violation.camera_id}"
        )

        body = (
            f"A safety violation was detected on Camera {violation.camera_id}.\n"
            f"Violation type: {violation.violation_type}\n"
            f"Confidence: {violation.confidence:.0%}\n"
            "Please review the attached frame if available."
        )
        message.attach(MIMEText(body, "plain"))

        if violation.frame_path:
            full_path = self._resolve_frame_path(violation.frame_path)
            if full_path and os.path.exists(full_path):
                try:
                    with open(full_path, "rb") as f:
                        part = MIMEBase("application", "octet-stream")
                        part.set_payload(f.read())
                    encoders.encode_base64(part)
                    part.add_header(
                        "Content-Disposition",
                        f"attachment; filename={os.path.basename(full_path)}",
                    )
                    message.attach(part)
                except Exception as exc:
                    logger.warning("Could not attach frame (%s): %s", full_path, exc)
            else:
                logger.warning(
                    "Frame path does not exist, sending email without attachment: %s",
                    full_path,
                )

        try:
            await aiosmtplib.send(
                message,
                hostname=host,
                port=settings.SMTP_PORT,
                username=sender,
                password=password,
                timeout=settings.ALERT_SMTP_TIMEOUT_SECONDS,
                **self._tls_settings(),
            )
            logger.info(
                "Email alert sent for camera %d (%s)",
                violation.camera_id,
                violation.violation_type,
            )
            return True
        except Exception as exc:
            logger.error("Failed to send email alert: %s", exc)
            return False
