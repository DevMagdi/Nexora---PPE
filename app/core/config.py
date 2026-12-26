from __future__ import annotations

import base64
import binascii
import ipaddress
import secrets
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.password_policy import generate_password, password_issues

# HS256 (RFC 7518, Section 3.2) needs a key of at least 32 bytes / 256 bits.
# PyJWT only emits InsecureKeyLengthWarning for short keys, so Mantik validates
# the secret at startup instead and fails fast with an actionable message.
JWT_SECRET_MIN_BYTES = 32
JWT_SECRET_MIN_UNIQUE_CHARS = 16


# A placeholder is refused, but a real random key must never be refused by accident.
# Substring matching on short tokens does exactly that: a base64 key of 43 characters
# contains "xxx" about once in 900 generated keys, so a customer's genuine key would
# stop a production start. Long tokens cannot occur by chance (a 6-character token
# appears in ~3 in a billion keys), so those are matched anywhere; short ones are only
# placeholders when the value starts with them, which is how a human writes one.
_STRONG_PLACEHOLDERS = (
    "changeme",
    "change-me",
    "change_me",
    "placeholder",
    "password",
    "passw0rd",
    "secret",
)
_WEAK_PLACEHOLDERS = ("xxx", "todo", "admin", "default", "example", "test")


def looks_like_placeholder(value: str) -> bool:
    lowered = value.strip().lower()
    if not lowered:
        return False
    if any(token in lowered for token in _STRONG_PLACEHOLDERS):
        return True
    # "xxx" or "todo" alone, or followed by a separator: how a person writes one. A
    # random key that merely starts with those letters is not a placeholder.
    for token in _WEAK_PLACEHOLDERS:
        if lowered == token or lowered.startswith((token + "-", token + "_", token + " ")):
            return True
    return False


def jwt_secret_issues(secret: str) -> list[str]:
    """Return human-readable problems with a JWT HMAC secret (empty = strong)."""
    value = secret or ""
    issues: list[str] = []
    secret_len = len(value.encode("utf-8"))
    if secret_len < JWT_SECRET_MIN_BYTES:
        issues.append(
            f"it is {secret_len} bytes long but HS256 needs at least "
            f"{JWT_SECRET_MIN_BYTES} bytes (RFC 7518, Section 3.2)"
        )
    if len(set(value)) < JWT_SECRET_MIN_UNIQUE_CHARS:
        issues.append("it looks low-entropy (too few distinct characters for a random secret)")
    return issues


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # Application
    APP_ENV: Literal["dev", "staging", "prod"] = "dev"
    LOG_LEVEL: str = "INFO"
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # Exact origins/hostnames; production rejects wildcard values.
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    ALLOWED_HOSTS: str = "*"
    # Only trust X-Forwarded-For from explicitly configured reverse proxies.
    TRUSTED_PROXIES: str = ""

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./ppe_detection.db"
    # A production installation refuses to start on a SQLite file unless this is set: in a
    # container the file lives in the writable layer and is deleted with the container.
    ALLOW_SQLITE_IN_PRODUCTION: bool = False
    DB_SQL_ECHO: bool = False
    DB_MIGRATION_CONNECT_TIMEOUT_SECONDS: int = 15
    DB_MIGRATION_LOCK_TIMEOUT_MS: int = 15_000
    # Startup waits for a database that is not up yet (compose ordering, a slow
    # managed instance) instead of dying on the first refused connection.
    DB_STARTUP_RETRY_ATTEMPTS: int = Field(default=5, ge=1, le=60)
    DB_STARTUP_RETRY_DELAY_SECONDS: float = Field(default=2.0, ge=0, le=60)

    # Authentication & bootstrap account. Defaults are random and development-only.
    JWT_SECRET: str = Field(default_factory=lambda: secrets.token_urlsafe(48))
    JWT_ALGORITHM: Literal["HS256"] = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    # The key the audit chain is sealed with. Separate from JWT_SECRET on purpose: rotating
    # one must not break the other, and a stolen session secret must not let an attacker
    # produce a trail that verifies. Falls back to JWT_SECRET only where nothing is deployed.
    AUDIT_CHAIN_KEY: str = ""
    # The role migrations run as, when it is not the role the application serves with. Empty
    # means one role for both, which is what a single-role install has and what every test
    # uses; the deployment's setup script fills it in.
    MIGRATION_DATABASE_URL: str = ""
    MEDIA_TOKEN_EXPIRE_MINUTES: int = 10
    ACCESS_COOKIE_NAME: str = "nexora_access"
    MEDIA_COOKIE_NAME: str = "nexora_media"
    # A small box gets a small pool: every idle connection is memory the request handlers
    # cannot use, and fifteen of them on a 512 MB instance is a real share of the ceiling.
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 2
    BOOTSTRAP_USERNAME: str = "admin"
    BOOTSTRAP_PASSWORD: str = Field(default_factory=generate_password)
    BACKUP_ENCRYPTION_KEY: str = ""
    # Encrypts camera credentials at rest. Never stored in the database, never logged.
    CAMERA_CREDENTIAL_KEY: str = ""
    BACKUP_DIR: str = "backups"

    # Source security (SSRF & path traversal protection)
    ALLOWED_RTSP_PREFIXES: str = ""
    ALLOWED_HTTP_CAMERA_PREFIXES: str = ""
    # Explicit opt-ins, strictly development-only. Never enable in staging/prod.
    ALLOW_LOOPBACK_HTTP_SOURCES: bool = False
    # Same dev-only escape hatch for RTSP, so a local relay (mediamtx/FFmpeg) on the
    # same host can be used for field trials. Production rejects loopback regardless.
    ALLOW_LOOPBACK_RTSP_SOURCES: bool = False
    ENABLE_USB_SOURCES: bool = False
    ALLOWED_USB_DEVICE_INDICES: str = "0"
    ALLOWED_VIDEO_DIR: str = ""

    # Login defense
    LOGIN_RATE_LIMIT: int = 5
    LOGIN_RATE_WINDOW_SECONDS: int = 60
    LOGIN_LOCKOUT_ATTEMPTS: int = 5
    LOGIN_LOCKOUT_MINUTES: int = 15

    # Exactly one deployment artifact (Model/ppe.pt); no fallback or secondary detector.
    PPE_MODEL_PATH: str = "Model/ppe.pt"
    # A host with a small memory ceiling (the free tier of a PaaS, 512 MB) cannot hold the
    # torch stack at boot. With this on, the checkpoint loads on the first request that
    # actually needs a detection: the console, the permission screens and the record all
    # work, and only the camera pipeline pays for the model.
    PPE_DETECTOR_LAZY: bool = False
    # Optional checkpoint-class -> product-class map, so a checkpoint that names its
    # classes differently needs no code change: "hardhat:Hardhat,no_helmet:NO-Hardhat".
    # Unknown product classes are rejected at startup; empty uses the built-in aliases.
    PPE_MODEL_CLASS_MAP: str = ""
    # Which runtime loads the checkpoint: auto (by file suffix), torch, or onnx.
    PPE_MODEL_BACKEND: Literal["auto", "torch", "onnx"] = "auto"
    # Class names in the ONNX graph's own order (the graph carries no names). Default is
    # the trained export's order: 0 Person, 1 goggles, 2 helmet, 3 no-goggles,
    # 4 no-helmet, 5 no-vest, 6 vest.
    PPE_ONNX_CLASSES: str = "Person,goggles,helmet,no-goggles,no-helmet,no-vest,vest"
    PPE_MODEL_SHA256: str = ""
    DETECTION_CONFIDENCE: float = Field(default=0.50, ge=0.45, le=0.95)
    DETECTION_NEGATIVE_CONFIDENCE: float = Field(default=0.60, ge=0.60, le=1.0)
    UPLOADS_DIR: str = "videos/uploads"
    MAX_UPLOAD_MB: int = Field(default=100, ge=1, le=1024)
    MAX_IMAGE_PIXELS: int = Field(default=24_000_000, ge=1)
    MAX_UPLOAD_VIDEO_SECONDS: int = Field(default=120, ge=1, le=3600)

    # Retention: the sweep that deletes a site's record once its approved setting says so.
    # Disabled or interval 0 means the sweep never runs; a stored setting with no approver is
    # never acted on either way.
    RETENTION_SWEEP_ENABLED: bool = True
    RETENTION_SWEEP_INTERVAL_HOURS: float = Field(default=6.0, ge=0, le=168)

    # Overdue violations: the sweep that moves a violation one role up the site's chain when
    # its due time passes with nobody acknowledging or closing it. It sends nothing and it is
    # not an alert channel; it changes who owns the row. Five minutes is the resolution at
    # which "past due" becomes "escalated" - the shortest due time is half an hour, so nobody
    # waits more than a sixth of their window for the move.
    VIOLATION_ESCALATION_ENABLED: bool = True
    VIOLATION_ESCALATION_INTERVAL_MINUTES: int = Field(default=5, ge=1, le=1440)

    # Violation frames storage
    FRAMES_DIR: str = "violation_frames"
    MAX_FRAME_AGE_DAYS: int = 30
    FRAME_CLEANUP_INTERVAL_HOURS: float = 6.0

    # Alert timing
    ALERT_COOLDOWN_SECONDS: int = 60
    VIOLATION_PERSIST_SECONDS: int = 8
    VIOLATION_PERSIST_FLOOR_SECONDS: int = 8
    ALERT_DISPLAY_SECONDS: float = 3.0
    # Alerts are owed, not queued: the violation and one alert row per channel are written in
    # the same transaction, and a worker drains them. A slow channel costs time, never the
    # alert.
    ALERT_MAX_ATTEMPTS: int = Field(default=6, ge=1, le=50)
    # The wait after a failed attempt doubles from here, up to the cap: a channel that is down
    # for an hour is asked a few times, not every poll.
    ALERT_RETRY_BACKOFF_SECONDS: float = Field(default=30.0, ge=0, le=3600)
    ALERT_RETRY_BACKOFF_MAX_SECONDS: float = Field(default=3600.0, ge=0, le=86400)
    # One pass takes at most this many owed alerts, and waits at most this long for a wake.
    ALERT_OUTBOX_BATCH: int = Field(default=20, ge=1, le=500)
    ALERT_OUTBOX_POLL_SECONDS: float = Field(default=2.0, ge=0.05, le=60)
    # A row claimed by a worker that then died is owed again after this long.
    ALERT_OUTBOX_CLAIM_LEASE_SECONDS: float = Field(default=300.0, ge=1, le=86400)
    # On shutdown, owed alerts get this long to finish before the process stops; the rows stay
    # in the database and the next start drains them.
    ALERT_SHUTDOWN_DRAIN_SECONDS: float = Field(default=5.0, ge=0, le=60)
    # One CSV export may not exceed this many rows; the API answers with a clear error
    # naming the limit so the caller narrows the range instead of exhausting memory.
    EXPORT_MAX_ROWS: int = Field(default=50_000, ge=1, le=1_000_000)
    # Equipment-to-person association distance as a multiple of the person's larger
    # side. 0 keeps the historical unbounded nearest-person behaviour.
    ASSOCIATION_MAX_DISTANCE_RATIO: float = Field(default=0.0, ge=0, le=10)

    # Camera loop timing
    FRAME_READ_RETRY_DELAY_SECONDS: float = 0.05
    # How often the shared model's counters are written down. They live in the database so a
    # killed process cannot erase them; this is how much counting a hard kill can still cost,
    # so it is short enough to be a rounding error and long enough not to be a write per frame.
    INFERENCE_COUNTER_FLUSH_SECONDS: float = Field(default=5.0, gt=0, le=600)
    STREAM_FPS_DELAY_SECONDS: float = 0.04
    # Best-effort OpenCV queue depth for live RTSP sources; 1 favors freshness.
    RTSP_OPEN_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=60)
    RTSP_READ_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=30)
    HTTP_SOURCE_OPEN_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=30)
    HTTP_SOURCE_READ_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=30)
    USB_OPEN_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=15)
    USB_READ_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0, le=10)
    CAMERA_MAX_READ_FAILURES: int = Field(default=3, ge=1, le=30)
    CAMERA_RECONNECT_ATTEMPTS: int = Field(default=5, ge=0, le=5)
    CAMERA_RECONNECT_DELAY_SECONDS: float = Field(default=2.0, ge=0, le=10)
    # Once the fast retries above are spent the manager keeps trying in the background
    # with a doubling delay, capped here. A camera must outlive an outage longer than
    # the fast budget instead of staying dead until someone restarts the service.
    CAMERA_RECOVERY_BACKOFF_MAX_SECONDS: float = Field(default=60.0, ge=1, le=3600)
    HLS_CACHE_MAX_MB: int = Field(default=128, ge=16, le=512)
    HLS_DECODE_FPS: float = Field(default=5.0, gt=0, le=15)
    CAMERA_CAPTURE_BUFFER_SIZE: int = 1
    CAMERA_FIRST_FRAME_TIMEOUT_SECONDS: float = 10.0
    CAMERA_FRAME_STALE_SECONDS: float = 15.0
    # A camera slower than this is reported as not running, however honest its cadence:
    # the effective threshold is max(CAMERA_FRAME_STALE_SECONDS, 3 x its own frame
    # interval), capped here so a dead camera is still noticed.
    CAMERA_FRAME_STALE_CAP_SECONDS: float = Field(default=120.0, gt=0, le=3600)

    # Email alerts
    SENDER_EMAIL: str = ""
    RECEIVER_EMAIL: str = ""
    EMAIL_PASSWORD: str = ""
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    # How the alert email starts TLS with the relay. This used to be a hardcoded
    # start_tls=True, which made email alerts impossible against a plain internal relay -
    # the normal thing inside a plant network - and reported the failure as a generic send
    # error. Three explicit modes:
    #   starttls - connect in clear text, then upgrade (the public-relay norm, port 587)
    #   ssl      - implicit TLS from the first byte (usually port 465)
    #   plain    - no TLS at all; only for a relay on a trusted network, and every send
    #              says so in the log
    SMTP_TLS_MODE: Literal["starttls", "ssl", "plain"] = "starttls"
    ALERT_SMTP_TIMEOUT_SECONDS: float = 10.0

    # Optional webhook alerts
    SLACK_WEBHOOK_URL: str = ""
    WEBHOOK_URL: str = ""
    WEBHOOK_TIMEOUT_SECONDS: float = 10.0

    # A rule that keeps alerting every cooldown for one continuous incident gets the
    # channel muted, which is the same as having no alert. After an alert, the rule must
    # be seen clear for this long before it may alert again. 0 = cooldown only.
    ALERT_REARM_SECONDS: int = Field(default=180, ge=0, le=86_400)

    # Telegram is the default supervisor channel: a bot is free, needs no business
    # account and carries a photo. WhatsApp Business API stays an optional configured
    # channel because the client pays for it.
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    TELEGRAM_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=60)

    # WhatsApp through the Meta Cloud API. A real channel, and the only one with a bill:
    # the client pays for a Business account and for conversations beyond the free tier.
    # Media is uploaded first and referenced by id; an unsolicited message outside the
    # 24-hour customer service window needs an approved template, which is what
    # WHATSAPP_TEMPLATE_NAME is for.
    WHATSAPP_CLOUD_TOKEN: str = ""
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_RECIPIENT: str = ""
    WHATSAPP_API_VERSION: str = "v21.0"
    WHATSAPP_TEMPLATE_NAME: str = ""
    WHATSAPP_TEMPLATE_LANGUAGE: str = "ar"
    WHATSAPP_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=60)

    # Camera health. A camera that goes blind must say so instead of leaving a calm
    # dashboard behind, so the manager checks every camera on this cadence.
    CAMERA_HEALTH_INTERVAL_SECONDS: float = Field(default=15.0, gt=0, le=300)
    # How often a manager that could not read its camera list at startup tries again. A box
    # that reboots before the database is ready used to come up watching nothing and stay that
    # way until somebody restarted the service; this retry is the difference between a plant
    # that recovers by itself and one that reads as empty on the console until an engineer
    # notices. Fifteen seconds is short enough to be invisible and long enough that a database
    # outage does not become a query a second.
    CAMERA_RELOAD_INTERVAL_SECONDS: float = Field(default=15.0, gt=0, le=300)
    # There is deliberately one staleness threshold, not two. Health used to keep its own
    # fixed one (CAMERA_HEALTH_STALE_SECONDS=20s) while the running check followed each
    # camera's own cadence, so the two disagreed in both directions: a 5-20 second window
    # where the API called a camera retrying and its badge still said ok, and a slow
    # camera declared blind at 20s while it was still delivering a frame every 20s.
    # Health now reads the same per-camera number the running check uses:
    # max(CAMERA_FRAME_STALE_SECONDS, 3 x the camera's frame interval), capped by
    # CAMERA_FRAME_STALE_CAP_SECONDS. A deployment that set the old variable sets
    # CAMERA_FRAME_STALE_SECONDS instead; the old name is gone rather than left behind as
    # a variable that does nothing.
    # A work zone is only meaningful if the camera still points where it did. The guard
    # compares the live view with a stored reference; a material change flags the zones
    # for confirmation instead of scoring against stale geometry.
    VIEW_GUARD_ENABLED: bool = True
    VIEW_GUARD_INTERVAL_SECONDS: float = Field(default=30.0, gt=0, le=3600)
    # Fraction of frame blocks that must differ before a view counts as changed.
    VIEW_GUARD_CHANGE_THRESHOLD: float = Field(default=0.40, gt=0.05, lt=1.0)
    VIEW_GUARD_CONSECUTIVE_CHECKS: int = Field(default=2, ge=1, le=10)
    # Clock drift: a device clock that disagrees with the server makes every timestamp
    # in an inspection report wrong.
    CLOCK_PROBE_ENABLED: bool = True
    CLOCK_PROBE_INTERVAL_SECONDS: float = Field(default=900.0, gt=0, le=86_400)
    CLOCK_PROBE_TIMEOUT_SECONDS: float = Field(default=4.0, gt=0, le=30)
    CLOCK_DRIFT_WARN_SECONDS: float = Field(default=60.0, gt=0, le=86_400)
    # Below this the stream is the DVR's substream, where a person at 10 m is ~131 px
    # instead of ~350 px. The product says so instead of quietly scoring a weak picture.
    STREAM_MIN_WIDTH: int = Field(default=960, ge=320, le=7680)
    STREAM_MIN_HEIGHT: int = Field(default=540, ge=240, le=4320)
    # The other end of the same question: a frame nobody can hold. An 8000x8000 frame is
    # 192 MB of uint8 in memory before the model sees it, and two inference slots make it
    # 400 MB on a box sized for a plant. The ceiling is the upload path's (MAX_IMAGE_PIXELS):
    # it is the same picture, and one number for both is one number to get right.
    STREAM_MAX_PIXELS: int = Field(default=24_000_000, ge=1)

    @model_validator(mode="after")
    def validate_production_security(self) -> Settings:
        from app.core.model_policy import validate_model_path

        validate_model_path(self.PPE_MODEL_PATH)
        from app.core.ppe import CANONICAL_CLASS_NAMES

        for source_name, canonical in self.model_class_map.items():
            if canonical not in CANONICAL_CLASS_NAMES:
                raise ValueError(
                    f"PPE_MODEL_CLASS_MAP maps {source_name!r} to unknown product class "
                    f"{canonical!r}; choose one of {', '.join(CANONICAL_CLASS_NAMES)}"
                )
        if self.PPE_MODEL_SHA256 and (
            len(self.PPE_MODEL_SHA256) != 64
            or any(c not in "0123456789abcdef" for c in self.PPE_MODEL_SHA256.lower())
        ):
            raise ValueError("PPE_MODEL_SHA256 must be a 64-character SHA-256 hex digest")
        if self.VIOLATION_PERSIST_SECONDS < 1 or self.VIOLATION_PERSIST_FLOOR_SECONDS < 1:
            raise ValueError("Violation persistence settings must be positive")
        if self.ALERT_COOLDOWN_SECONDS < 1:
            raise ValueError("ALERT_COOLDOWN_SECONDS must be positive")
        for proxy in self.TRUSTED_PROXIES.split(","):
            if proxy.strip():
                ipaddress.ip_network(proxy.strip(), strict=False)
        if self.LOGIN_RATE_LIMIT < 1 or self.LOGIN_RATE_WINDOW_SECONDS < 1:
            raise ValueError("Login rate limit settings must be positive")
        if self.LOGIN_LOCKOUT_ATTEMPTS < 1 or self.LOGIN_LOCKOUT_MINUTES < 1:
            raise ValueError("Login lockout settings must be positive")
        if self.DB_MIGRATION_CONNECT_TIMEOUT_SECONDS < 1:
            raise ValueError("DB_MIGRATION_CONNECT_TIMEOUT_SECONDS must be positive")
        if self.DB_MIGRATION_LOCK_TIMEOUT_MS < 1:
            raise ValueError("DB_MIGRATION_LOCK_TIMEOUT_MS must be positive")
        if self.CAMERA_FIRST_FRAME_TIMEOUT_SECONDS <= 0 or self.CAMERA_FRAME_STALE_SECONDS <= 0:
            raise ValueError("Camera frame timeout settings must be positive")
        if self.CAMERA_CAPTURE_BUFFER_SIZE < 1:
            raise ValueError("CAMERA_CAPTURE_BUFFER_SIZE must be at least 1")

        # A short JWT secret triggers PyJWT's InsecureKeyLengthWarning at login
        # time and makes session/media tokens forgeable, so reject it in every
        # environment (dev included) instead of only warning in the request log.
        # The random dev default is strong; only an explicitly configured weak
        # value can reach this error.
        secret_issues = jwt_secret_issues(self.JWT_SECRET)
        if secret_issues:
            raise ValueError(
                "JWT_SECRET is too weak for HS256: "
                + "; ".join(secret_issues)
                + ". Generate a strong value with `python scripts/gen_jwt_secret.py` "
                "and set JWT_SECRET in your .env (or unset it in dev to use an "
                "ephemeral random key)."
            )

        dev_only_sources = (
            self.ENABLE_USB_SOURCES,
            self.ALLOW_LOOPBACK_HTTP_SOURCES,
            self.ALLOW_LOOPBACK_RTSP_SOURCES,
        )
        if any(dev_only_sources) and self.APP_ENV != "dev":
            raise ValueError("USB and loopback HTTP/RTSP sources are development-only")
        if not self.usb_device_indices or any(i < 0 or i > 15 for i in self.usb_device_indices):
            raise ValueError("ALLOWED_USB_DEVICE_INDICES must contain indices between 0 and 15")
        for prefix in self.http_camera_prefixes:
            parsed = urlsplit(prefix)
            try:
                port = parsed.port
            except ValueError:
                raise ValueError("Invalid ALLOWED_HTTP_CAMERA_PREFIXES port") from None
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or "*" in prefix
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or port == 0
                or "\\" in prefix
            ):
                raise ValueError("Invalid ALLOWED_HTTP_CAMERA_PREFIXES entry")

        if self.APP_ENV not in {"staging", "prod"}:
            return self

        # One message, naming everything that is missing. The chain key is in the same list
        # because it is missing for the same reason, and because a second message for it would
        # be reachable only in states the first one already covers. What the chain key needs
        # that the others do not is the consequence, so the message carries it: the trail keyed
        # to JWT_SECRET (or to a key generated per process) stops verifying on the next rotation
        # or restart, and that is only discovered when somebody needs the evidence.
        missing_secrets = [
            name
            for name in (
                "JWT_SECRET",
                "AUDIT_CHAIN_KEY",
                "BOOTSTRAP_PASSWORD",
                "BACKUP_ENCRYPTION_KEY",
                "CAMERA_CREDENTIAL_KEY",
            )
            # Presence is not a value: `AUDIT_CHAIN_KEY=` in a .env sets the field and leaves it
            # empty, which used to pass here and then fail at the first audited action - a 500
            # after a clean boot.
            if name not in self.model_fields_set or not str(getattr(self, name) or "").strip()
        ]
        if missing_secrets:
            message = f"{self.APP_ENV} requires explicitly configured secrets: " + ", ".join(
                missing_secrets
            )
            if "AUDIT_CHAIN_KEY" in missing_secrets:
                message += (
                    ". AUDIT_CHAIN_KEY is the audit chain's own key: without it the trail is "
                    "sealed with JWT_SECRET (or with a key generated per process), so the next "
                    "JWT_SECRET rotation or restart makes every stored row fail verification at "
                    "its first sealed row. Set it to the JWT_SECRET value only if you accept "
                    "that coupling deliberately."
                )
            raise ValueError(message)

        # A placeholder that reaches staging or production is worse than a missing
        # value: it starts, it looks configured, and it protects nothing.
        for name in (
            "JWT_SECRET",
            "AUDIT_CHAIN_KEY",
            "BOOTSTRAP_PASSWORD",
            "BACKUP_ENCRYPTION_KEY",
            "CAMERA_CREDENTIAL_KEY",
        ):
            value = str(getattr(self, name) or "").strip()
            if value and looks_like_placeholder(value):
                raise ValueError(
                    f"{name} looks like a placeholder; set a real value before running "
                    f"in {self.APP_ENV}"
                )

        # JWT strength is already enforced for every environment above; production
        # additionally requires the secret to be explicitly configured (checked
        # via model_fields_set) instead of falling back to a random default.
        issues = password_issues(self.BOOTSTRAP_PASSWORD, self.BOOTSTRAP_USERNAME)
        if issues:
            raise ValueError("BOOTSTRAP_PASSWORD does not meet policy: " + "; ".join(issues))
        try:
            backup_key = base64.urlsafe_b64decode(
                self.BACKUP_ENCRYPTION_KEY + "=" * (-len(self.BACKUP_ENCRYPTION_KEY) % 4)
            )
        except (binascii.Error, ValueError) as exc:
            raise ValueError("BACKUP_ENCRYPTION_KEY must be a URL-safe base64 256-bit key") from exc
        if len(backup_key) != 32:
            raise ValueError("BACKUP_ENCRYPTION_KEY must decode to exactly 32 bytes")
        try:
            camera_key = base64.urlsafe_b64decode(
                self.CAMERA_CREDENTIAL_KEY + "=" * (-len(self.CAMERA_CREDENTIAL_KEY) % 4)
            )
        except (binascii.Error, ValueError) as exc:
            raise ValueError("CAMERA_CREDENTIAL_KEY must be a URL-safe base64 256-bit key") from exc
        if len(camera_key) != 32:
            raise ValueError("CAMERA_CREDENTIAL_KEY must decode to exactly 32 bytes")

        if not 60 <= self.ACCESS_TOKEN_EXPIRE_MINUTES <= 480:
            raise ValueError("Production access tokens must expire between 60 and 480 minutes")
        if not 5 <= self.MEDIA_TOKEN_EXPIRE_MINUTES <= 15:
            raise ValueError("MEDIA_TOKEN_EXPIRE_MINUTES must be between 5 and 15 minutes")
        if self.DB_SQL_ECHO:
            raise ValueError("DB_SQL_ECHO must be disabled in production")

        origins = self.cors_origins
        if not origins or any("*" in origin for origin in origins):
            raise ValueError(
                "Production CORS_ORIGINS must contain exact trusted origins; wildcards are forbidden"
            )
        for origin in origins:
            parsed = urlsplit(origin)
            try:
                port = parsed.port
                if port == 0:
                    raise ValueError("origin port cannot be zero")
            except ValueError as exc:
                raise ValueError(f"Invalid CORS origin: {origin!r}") from exc
            if parsed.scheme != "https" or not parsed.netloc or parsed.path not in {"", "/"}:
                raise ValueError(f"Invalid CORS origin: {origin!r}")
            if parsed.query or parsed.fragment or parsed.username or parsed.password:
                raise ValueError(f"Invalid CORS origin: {origin!r}")

        hosts = self.allowed_hosts
        if not hosts or any("*" in host for host in hosts):
            raise ValueError(
                "Production ALLOWED_HOSTS must list exact hostnames; wildcards are forbidden"
            )
        for host in hosts:
            parsed_host = urlsplit(f"//{host}")
            try:
                port = parsed_host.port
                if port == 0:
                    raise ValueError("host port cannot be zero")
            except ValueError as exc:
                raise ValueError(f"Invalid ALLOWED_HOSTS entry: {host!r}") from exc
            if (
                not parsed_host.hostname
                or parsed_host.path
                or parsed_host.query
                or parsed_host.fragment
                or parsed_host.username
                or parsed_host.password
            ):
                raise ValueError(f"Invalid ALLOWED_HOSTS entry: {host!r}")

        if not self.rtsp_prefixes and not self.http_camera_prefixes:
            raise ValueError(
                "Production must set ALLOWED_RTSP_PREFIXES or ALLOWED_HTTP_CAMERA_PREFIXES"
            )
        for prefix in self.rtsp_prefixes:
            parsed = urlsplit(prefix)
            try:
                port = parsed.port
                if port == 0:
                    raise ValueError("camera port cannot be zero")
            except ValueError as exc:
                raise ValueError(f"Invalid ALLOWED_RTSP_PREFIXES entry: {prefix!r}") from exc
            if (
                "*" in prefix
                or parsed.scheme not in {"rtsp", "rtsps"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError(f"Invalid ALLOWED_RTSP_PREFIXES entry: {prefix!r}")

        if not self.ALLOWED_VIDEO_DIR or not self.ALLOWED_VIDEO_DIR.strip():
            raise ValueError("Production must set ALLOWED_VIDEO_DIR to a dedicated video directory")
        if not self.ALLOWED_VIDEO_DIR.startswith("/"):
            raise ValueError("Production ALLOWED_VIDEO_DIR must be an absolute path")
        if Path(self.ALLOWED_VIDEO_DIR).resolve() == Path("/"):
            raise ValueError("Production ALLOWED_VIDEO_DIR must not be the filesystem root")
        if not self.BACKUP_DIR.startswith("/"):
            raise ValueError("Production BACKUP_DIR must be an absolute path")

        return self

    @property
    def cors_origins(self) -> list[str]:
        return [
            origin.strip().rstrip("/") for origin in self.CORS_ORIGINS.split(",") if origin.strip()
        ]

    @property
    def allowed_hosts(self) -> list[str]:
        return [host.strip().lower() for host in self.ALLOWED_HOSTS.split(",") if host.strip()]

    @property
    def trusted_proxy_networks(self) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for value in self.TRUSTED_PROXIES.split(","):
            value = value.strip()
            if value:
                networks.append(ipaddress.ip_network(value, strict=False))
        return networks

    @property
    def http_camera_prefixes(self) -> list[str]:
        return [
            item.strip().rstrip("/")
            for item in self.ALLOWED_HTTP_CAMERA_PREFIXES.split(",")
            if item.strip()
        ]

    @property
    def usb_device_indices(self) -> set[int]:
        try:
            return {
                int(item.strip())
                for item in self.ALLOWED_USB_DEVICE_INDICES.split(",")
                if item.strip()
            }
        except ValueError:
            raise ValueError(
                "ALLOWED_USB_DEVICE_INDICES must be comma-separated integers"
            ) from None

    @property
    def onnx_class_names(self) -> dict[int, str]:
        names = [part.strip() for part in str(self.PPE_ONNX_CLASSES).split(",") if part.strip()]
        if not names:
            raise ValueError("PPE_ONNX_CLASSES must list the checkpoint's class names in order")
        return dict(enumerate(names))

    @property
    def model_class_map(self) -> dict[str, str]:
        """Checkpoint class name -> product class, from PPE_MODEL_CLASS_MAP.

        Format: comma-separated ``checkpoint_name:Product Class`` pairs, e.g.
        ``hardhat:Hardhat,no_helmet:NO-Hardhat``. Names are matched case- and
        separator-insensitively, so ``no-helmet`` and ``no_helmet`` are the same key.
        """
        from app.core.ppe import class_key

        mapping: dict[str, str] = {}
        for entry in str(self.PPE_MODEL_CLASS_MAP or "").split(","):
            entry = entry.strip()
            if not entry:
                continue
            if ":" not in entry:
                raise ValueError(
                    f"PPE_MODEL_CLASS_MAP entry {entry!r} must look like checkpoint_name:Product Class"
                )
            source_name, canonical = entry.split(":", 1)
            mapping[class_key(source_name)] = canonical.strip()
        return mapping

    @property
    def rtsp_prefixes(self) -> list[str]:
        return [
            item.strip().rstrip("/")
            for item in self.ALLOWED_RTSP_PREFIXES.split(",")
            if item.strip()
        ]


settings = Settings()
