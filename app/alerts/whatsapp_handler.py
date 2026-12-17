"""WhatsApp alerts through the Meta Cloud API.

WhatsApp is where Egyptian supervisors actually are, so it is a real channel, not an
aspiration. It is also the only channel with a bill attached: the Cloud API needs a
WhatsApp Business account, a phone number and a Meta app, and the client pays for
conversations beyond the free tier. That is why Telegram stays the default and this is
a configured option.

Five things about the Cloud API shape matter here, and four of them are easy to get
wrong:

- media is not attached to a message; it is uploaded first, and the message then refers
  to the returned media id. A caption travels with the image message, not beside it.
- a free-form message may only be sent inside the 24-hour customer service window, which
  a message *from the supervisor* opens. Outside it Meta accepts an approved template and
  nothing else, so an alert to a supervisor who has not written to the number in a day
  has to be a template message.
- a template's shape is fixed when Meta approves it: how many variables the body carries,
  whether it has a media header, which language code it was created under. A send that
  does not match it is refused (132000, 132001, 132012), so the template the client
  submits and the payload built here have to be the same object. `ALERT_PARAMETERS` and
  `TEMPLATE_BODY_AR` below are that definition, and `docs/WHATSAPP_TEMPLATES_AR.md` is
  the copy the client submits; a test asserts the two agree.
- an accepted request is not a delivered message. The Messages API answers 200 when it
  accepts the send and delivers the outcome later on the `messages` webhook, which this
  app does not expose yet. What is recorded here is the refusal, which is the half that
  would otherwise be silent.
- a refused request is retried once, and only when Meta answered that it refused it, so
  nothing had reached the supervisor. A network error is recorded instead of retried: the
  request may have arrived and only the reply been lost, and a supervisor reading the same
  alert twice is worse than one recorded failure with its code on it.

Read on 17 Dec 2026, because this API moves and a remembered payload is a wrong payload:

- send a utility template (payload shape, media header, named parameters):
  https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/utility-templates/utility-templates.md
- template components and their send syntax:
  https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/components.md
- media header, id versus link:
  https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/template-media.md
- service messages and the 24-hour window:
  https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/send-messages.md
- error codes, which is what the classification below is built on:
  https://developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes
- template status webhook, for approval, rejection and pausing:
  https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/message_template_status_update.md

A refused send is never silent: it is classified (template, config, recipient, account or
transient), logged with Meta's error code and trace id, and left on `last_error` so the
dispatcher can put the reason into `alert_log` instead of "see handler logs".
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from app.alerts.arabic import (
    HEALTH_KIND_LABELS,
    format_site_time,
    render_health_message,
    render_violation_message,
    violation_label,
)
from app.alerts.base import AlertHandler
from app.core.config import settings
from app.core.logging import get_logger
from app.core.violation_checker import ViolationEvent

logger = get_logger(__name__)

_GRAPH = "https://graph.facebook.com"
_MAX_CAPTION = 1024
_MAX_BODY = 4096
_MAX_IMAGE_BYTES = 5 * 1024 * 1024
# A body parameter is a single value inside a sentence, and Meta caps it at 1024
# characters. Values are collapsed to one line and truncated to that length.
_MAX_PARAMETER = 1024
# A parameter cannot be empty, and an alert line that says nothing is worse than one
# that says "not recorded", so an absent zone or site reads as a dash.
_EMPTY_VALUE = "—"

# The upload declares its own content type, so a PNG frame sent as image/jpeg is a
# rejected upload and a lost photo. Frames are JPEG unless the source says otherwise.
_IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}

# One more attempt, and only when Meta refused the request itself (see `should_retry`).
# Short enough that a supervisor waits through it, long enough that a throughput limit
# has a chance of having passed.
_RETRY_DELAY_SECONDS = 2.0

# The templates the client submits, and the parameters they carry in this order. Two,
# because a template with an image header must receive an image on every send, and a
# camera-health alert (or a frame that failed to upload) has none: the text template is
# what keeps that alert from being lost. Same body text in both, so the message reads the
# same either way.
PHOTO_TEMPLATE_NAME = "nexora_alert_photo"
TEXT_TEMPLATE_NAME = "nexora_alert"

ALERT_PARAMETERS: tuple[str, ...] = (
    "alert_summary",
    "camera",
    "zone",
    "site",
    "time",
    "alert_id",
)

# The approved body text, positional form, exactly as the client is told to submit it.
# It lives here so the submission document and the payload cannot drift apart.
TEMPLATE_BODY_AR = (
    "⚠️ {{1}}\nالكاميرا: {{2}}\nالمنطقة: {{3}}\nالمصنع: {{4}}\nالوقت: {{5}}\nرقم التنبيه: {{6}}"
)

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
    return [
        recipient
        for recipient in (normalize_recipient(item) for item in (value or "").split(","))
        if recipient
    ]


def normalize_recipient(raw: str) -> str:
    """Digits, plus a leading + if it was there.

    Meta's own examples send both "16505551234" and "+16505551234", so the plus is kept;
    spaces, dashes and brackets from a number copied out of a phone book are not
    something the API accepts, and a stray space comes back as a 131009 that says
    nothing about the space.
    """
    digits = "".join(character for character in raw if character.isdigit())
    if not digits:
        return ""
    return ("+" if raw.strip().startswith("+") else "") + digits


def whatsapp_configured() -> bool:
    # Every half stripped and required: a blank token with a valid recipient is not a channel, and
    # a predicate that says otherwise is the lie the startup check exists to prevent.
    return bool(
        settings.WHATSAPP_CLOUD_TOKEN.strip()
        and settings.WHATSAPP_PHONE_NUMBER_ID.strip()
        and configured_recipients()
    )


def configured_template_setting(name: str, default: str) -> str:
    """A template setting that may not be declared in `app/core/config.py` yet.

    The settings object is read first, so the day these two fields are declared there
    nothing in this module changes; until then an operator can set them in the
    environment, and the canonical name the client was told to create is the default.
    """
    declared = getattr(settings, name, None)
    if declared:
        return str(declared)
    return os.environ.get(name, "") or default


def parameter_value(raw: Any) -> str:
    """One line, never empty, never over the API's per-parameter limit.

    A parameter is substituted into a sentence in the template body, so a value carrying
    a newline or a run of spaces does not render as the line it was written as. Collapsing
    it here is the difference between "المنطقة: خط التعبئة" and a body that breaks apart
    on the phone.
    """
    text = " ".join(str(raw).split()) if raw is not None else ""
    return (text or _EMPTY_VALUE)[:_MAX_PARAMETER]


def _image_content_type(path: str) -> str:
    return _IMAGE_TYPES.get(os.path.splitext(path)[1].lower(), "image/jpeg")


@dataclass(frozen=True)
class AlertTemplate:
    """One approved template, and how to fill it.

    `parameter_format` is not cosmetic: a template created with positional variables
    ({{1}}, {{2}} …) refuses `parameter_name`, and one created with named variables
    ({{camera}}) refuses a payload without it. The refusal is 132012 / 132000, so the
    format travels with the template instead of being assumed at the call site.
    """

    name: str
    language: str
    parameters: tuple[str, ...] = ALERT_PARAMETERS
    header: Literal["image"] | None = None
    parameter_format: Literal["positional", "named"] = "positional"

    def body_parameters(self, values: Mapping[str, Any]) -> list[dict[str, Any]]:
        parameters: list[dict[str, Any]] = []
        for name in self.parameters:
            entry: dict[str, Any] = {"type": "text"}
            if self.parameter_format == "named":
                entry["parameter_name"] = name
            entry["text"] = parameter_value(values.get(name))
            parameters.append(entry)
        return parameters

    def message(self, values: Mapping[str, Any], media_id: str | None = None) -> dict[str, Any]:
        """The `type: template` body of a Messages API request, as Meta documents it."""
        components: list[dict[str, Any]] = []
        if self.header == "image":
            if not media_id:
                raise ValueError("an image-header template cannot be sent without media")
            components.append(
                {
                    "type": "header",
                    "parameters": [{"type": "image", "image": {"id": media_id}}],
                }
            )
        components.append({"type": "body", "parameters": self.body_parameters(values)})
        return {
            "type": "template",
            "template": {
                "name": self.name,
                "language": {"code": self.language},
                "components": components,
            },
        }


# ---------------------------------------------------------------------------
# What went wrong, in the terms the alert log and the screen use
# ---------------------------------------------------------------------------
#
# `alert_log.error_msg` holds one of these codes and nothing else: the screen translates
# the code, so a channel that writes its own sentence into that column is a second author
# of the same column, and the screen ends up showing a raw English string in an Arabic
# page. The channel's own words go in `error_detail`, in English, for the log and the
# tooltip.
#
# Meta's error codes, grouped by who has to fix the problem. Reading `code` and
# `error_data.details` rather than the HTTP status is what Meta recommends, because a 400
# covers everything from an expired token to a template paused for low quality.
#
# Four codes were added to the alert path's list for this channel, because a WhatsApp
# failure that is one of them cannot be expressed by the others and each sends the reader
# somewhere different: `template_mismatch` (a content or variable rewrite),
# `template_paused` (a resubmission), `recipient_unreachable` (a wrong number) and
# `account_restricted` (a payment or an appeal).

FailureCategory = Literal["template", "config", "recipient", "account", "transient"]

_ERROR_CODES: dict[int, tuple[str, FailureCategory, bool, str]] = {
    # The approved template and this payload are not the same shape, or it is not approved.
    132001: (
        "no_template_for_language",
        "template",
        False,
        "the template does not exist in this language or is not approved yet",
    ),
    132000: (
        "template_mismatch",
        "template",
        False,
        "the number of variables sent does not match the approved template",
    ),
    132005: (
        "template_mismatch",
        "template",
        False,
        "the translated template text is longer than Meta allows",
    ),
    132007: (
        "template_mismatch",
        "template",
        False,
        "the template content violates a WhatsApp policy",
    ),
    132012: (
        "template_mismatch",
        "template",
        False,
        "the variable format does not match the approved template",
    ),
    132018: (
        "template_mismatch",
        "template",
        False,
        "Meta rejected the template variables during validation",
    ),
    132015: (
        "template_paused",
        "template",
        False,
        "the template is paused for low quality and cannot be sent",
    ),
    132016: (
        "template_paused",
        "template",
        False,
        "the template is permanently disabled after repeated pausing, and a new one is needed",
    ),
    # Our own configuration: the message was never going to be accepted.
    131047: (
        "outside_service_window",
        "config",
        False,
        "more than 24 hours have passed since the supervisor last wrote, and no approved "
        "template is configured",
    ),
    131008: ("handler_failed", "config", False, "a required field is missing from the request"),
    131009: ("handler_failed", "config", False, "a field value is not valid"),
    100: ("handler_failed", "config", False, "the request is not valid"),
    190: (
        "auth_failed",
        "config",
        False,
        "the WhatsApp access token is expired or not valid, and needs renewing",
    ),
    # The recipient's side.
    131026: (
        "recipient_unreachable",
        "recipient",
        False,
        "the number is not on WhatsApp, or its WhatsApp version is too old",
    ),
    131050: (
        "recipient_unreachable",
        "recipient",
        False,
        "the recipient has stopped marketing messages from this number",
    ),
    130403: (
        "recipient_unreachable",
        "recipient",
        False,
        "the recipient has blocked the factory number on WhatsApp",
    ),
    # The business account.
    131042: (
        "account_restricted",
        "account",
        False,
        "the WhatsApp Business account has a payment problem",
    ),
    131031: (
        "account_restricted",
        "account",
        False,
        "the WhatsApp Business account is restricted or disabled",
    ),
    368: (
        "account_restricted",
        "account",
        False,
        "the WhatsApp Business account is restricted for a policy violation",
    ),
    # Worth another attempt.
    130429: (
        "rate_limited",
        "transient",
        True,
        "the sending limit for this phone number has been reached",
    ),
    131056: (
        "rate_limited",
        "transient",
        True,
        "too many messages were sent to the same number in a short time",
    ),
    131000: ("network_error", "transient", True, "Meta reported an unknown error"),
    131016: ("network_error", "transient", True, "Meta's service is temporarily unavailable"),
    133004: ("network_error", "transient", True, "Meta's service is temporarily unavailable"),
    131057: ("network_error", "transient", True, "the WhatsApp Business account is in maintenance"),
    131053: (
        "media_too_large",
        "transient",
        True,
        "the media used in the message could not be uploaded",
    ),
}

_UNKNOWN_CODE = (
    "handler_failed",
    "transient",
    True,
    "Meta refused the message with an error code our table does not know",
)
_SERVER_ERROR = ("network_error", "transient", True, "Meta's service returned an error")
_UNREACHABLE = ("network_error", "transient", True, "the request to Meta could not be completed")


@dataclass(frozen=True)
class DeliveryFailure:
    """One refusal: the code the screen translates, and the sentence the log keeps."""

    code_name: str
    category: FailureCategory
    retryable: bool
    reason_en: str
    code: int | None = None
    detail: str = ""
    http_status: int | None = None
    fbtrace_id: str | None = None
    template: str | None = None

    def log_message(self) -> str:
        """A developer line: no token, no request body, Meta's own identifiers."""
        parts = [
            f"code={self.code_name}",
            f"category={self.category}",
            f"retryable={self.retryable}",
        ]
        if self.code is not None:
            parts.append(f"meta_code={self.code}")
        if self.http_status is not None:
            parts.append(f"http={self.http_status}")
        if self.template:
            parts.append(f"template={self.template}")
        if self.detail:
            parts.append(f"detail={self.detail[:300]}")
        if self.fbtrace_id:
            parts.append(f"fbtrace={self.fbtrace_id}")
        return " ".join(parts)

    def alert_log_detail(self) -> str:
        """English, one line, for `alert_log.error_detail` and the tooltip.

        The code carries the meaning; this carries the identifiers someone needs to act:
        which template, which Meta code, which trace.
        """
        identifiers = []
        if self.detail:
            identifiers.append(self.detail[:200])
        if self.template:
            identifiers.append(f"template {self.template}")
        if self.code is not None:
            identifiers.append(f"WhatsApp code {self.code}")
        if self.fbtrace_id:
            identifiers.append(f"trace {self.fbtrace_id}")
        sentence = f"WhatsApp refused the message: {self.reason_en}"
        return f"{sentence} ({'; '.join(identifiers)})" if identifiers else sentence


# The last refusal of the send running in this task, not of the handler object.
#
# One handler instance serves every camera, and two cameras alerting at the same moment
# run in two tasks. As a plain attribute, the second send would clear the first one's
# reason, or worse, leave its own there for the first one to be recorded with, and
# alert_log would carry a failure that belongs to another alert. A context variable is
# per task, and `send` runs inside the task that later reads it.
_last_failure: ContextVar[DeliveryFailure | None] = ContextVar(
    "whatsapp_last_failure", default=None
)


def classify_error(
    status: int | None, payload: Any, *, template: str | None = None
) -> DeliveryFailure:
    """Turn a Graph API refusal into a category, a retry decision and a sentence."""
    error = payload.get("error") if isinstance(payload, Mapping) else None
    code: int | None = None
    detail = ""
    trace: str | None = None
    if isinstance(error, Mapping):
        raw_code = error.get("code")
        code = raw_code if isinstance(raw_code, int) else None
        data = error.get("error_data")
        details = data.get("details") if isinstance(data, Mapping) else None
        detail = str(details or error.get("message") or "")
        raw_trace = error.get("fbtrace_id")
        trace = str(raw_trace) if raw_trace else None

    if status is not None and status >= 500:
        code_name, category, retryable, reason = _SERVER_ERROR
    else:
        code_name, category, retryable, reason = _ERROR_CODES.get(code, _UNKNOWN_CODE)

    return DeliveryFailure(
        code_name=code_name,
        category=category,
        retryable=retryable,
        reason_en=reason,
        code=code,
        detail=detail,
        http_status=status,
        fbtrace_id=trace,
        template=template,
    )


def should_retry(failure: DeliveryFailure) -> bool:
    """Whether a second attempt is safe, not whether it might help.

    Only a refusal that came back as a response is retried: Meta answered, so it did not
    accept the message and nothing reached the supervisor. A network error is not retried
    here even though its category is transient, because the request may have arrived and
    only the reply been lost, and a supervisor reading the same alert twice is a worse
    outcome than one recorded failure with its code on it.
    """
    return failure.retryable and failure.http_status is not None


def _error_payload(response: httpx.Response) -> dict[str, Any]:
    """The Graph error object, or {} when the reply is not JSON at all."""
    try:
        body = response.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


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
        text_template_name: str | None = None,
        template_parameter_format: Literal["positional", "named"] | None = None,
    ) -> None:
        self._token = settings.WHATSAPP_CLOUD_TOKEN if token is None else token
        self._phone_id = (
            settings.WHATSAPP_PHONE_NUMBER_ID if phone_number_id is None else phone_number_id
        )
        raw_recipients = configured_recipients() if recipients is None else recipients
        # dict.fromkeys keeps the first occurrence and the order: the same number written
        # twice in the setting is one supervisor, and sending the alert twice because of a
        # comma is the kind of duplicate that makes people mute the channel.
        unique: dict[str, str] = {}
        for item in raw_recipients:
            clean = normalize_recipient(item)
            if clean:
                unique.setdefault(clean.lstrip("+"), clean)
        self._recipients = list(unique.values())
        self.frames_dir = settings.FRAMES_DIR if frames_dir is None else frames_dir
        self._version = api_version or settings.WHATSAPP_API_VERSION
        photo_name = settings.WHATSAPP_TEMPLATE_NAME if template_name is None else template_name
        # Same rule as template_name: None means "take the setting", "" means "none".
        language = (
            settings.WHATSAPP_TEMPLATE_LANGUAGE if template_language is None else template_language
        )
        text_name = (
            configured_template_setting("WHATSAPP_TEXT_TEMPLATE_NAME", TEXT_TEMPLATE_NAME)
            if text_template_name is None
            else text_template_name
        )
        parameter_format = template_parameter_format
        if parameter_format is None:
            parameter_format = configured_template_setting(
                "WHATSAPP_TEMPLATE_PARAMETER_FORMAT", "positional"
            )
        if parameter_format not in ("positional", "named"):
            # A typo in a setting must not quietly send the wrong shape: the template
            # refuses it (132012) and that refusal is recorded, but say so here too.
            logger.warning(
                "Unknown WHATSAPP_TEMPLATE_PARAMETER_FORMAT %r; using positional",
                parameter_format,
            )
            parameter_format = "positional"
        # No configured template means no approved template, so the channel falls back to
        # free-form messages and refuses outside the window with 131047, which is recorded.
        self._templates = bool(photo_name)
        self._photo_template = AlertTemplate(
            name=photo_name or PHOTO_TEMPLATE_NAME,
            language=language,
            header="image",
            parameter_format=parameter_format,
        )
        self._text_template = AlertTemplate(
            name=text_name,
            language=language,
            parameter_format=parameter_format,
        )
        # The dispatcher records a row per handler attempt and reads `last_error` after
        # `send` returns; see the context variable below for why it is not an attribute.

    # -- what went wrong, for whoever records it --------------------------

    @property
    def last_failure(self) -> DeliveryFailure | None:
        return _last_failure.get()

    @property
    def last_error_code(self) -> str | None:
        """One of the alert path's codes, for `alert_log.error_msg`. The screen translates it."""
        failure = _last_failure.get()
        return failure.code_name if failure is not None else None

    @property
    def last_error_detail(self) -> str | None:
        """English, for `alert_log.error_detail`: the log line and the tooltip."""
        failure = _last_failure.get()
        return failure.alert_log_detail() if failure is not None else None

    @property
    def last_error(self) -> str | None:
        """The detail. Kept so a caller that writes `last_error` into the detail column
        keeps working; the code column takes `last_error_code`."""
        return self.last_error_detail

    # -- plumbing ---------------------------------------------------------

    def _base(self) -> str:
        return f"{_GRAPH}/{self._version}"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def _resolve_frame(self, frame_path: str | None) -> str | None:
        if not frame_path:
            return None
        cleaned = frame_path.replace("\\", "/")
        # An absolute path is the frame the caller already resolved; a relative one is
        # relative to the frames directory. (This used to strip the leading slash first,
        # which made every absolute path look relative and quietly look in the wrong place.)
        if os.path.isabs(cleaned):
            return cleaned
        return os.path.join(self.frames_dir, cleaned.lstrip("/"))

    def _reset(self) -> None:
        """Forget the previous send's outcome before this one starts."""
        _last_failure.set(None)

    def _fail(self, failure: DeliveryFailure) -> None:
        _last_failure.set(failure)
        logger.error("WhatsApp alert not delivered: %s", failure.log_message())

    async def _upload_image(self, frame_path: str) -> str | None:
        """Upload the evidence frame. A failure here costs the photo, not the alert."""
        if not os.path.isfile(frame_path):
            logger.warning("WhatsApp evidence frame is missing; sending without it")
            return None
        if os.path.getsize(frame_path) > _MAX_IMAGE_BYTES:
            logger.warning("Evidence frame too large for WhatsApp; sending without it")
            return None
        with open(frame_path, "rb") as handle:
            payload = handle.read()
        content_type = _image_content_type(frame_path)
        try:
            response = await shared_client().post(
                f"{self._base()}/{self._phone_id}/media",
                headers=self._headers(),
                data={"messaging_product": "whatsapp", "type": content_type},
                files={"file": (os.path.basename(frame_path), payload, content_type)},
            )
        except Exception as exc:
            logger.warning(
                "WhatsApp media upload failed (%s); sending without the photo", type(exc).__name__
            )
            return None
        if response.status_code >= 400:
            failure = classify_error(response.status_code, _error_payload(response))
            logger.warning(
                "WhatsApp media upload rejected, sending without the photo: %s",
                failure.log_message(),
            )
            return None
        try:
            media_id = response.json().get("id")
        except Exception:
            media_id = None
        if not media_id:
            logger.warning("WhatsApp media upload returned no id; sending without the photo")
            return None
        return str(media_id)

    async def _post(
        self, to: str, body: dict, *, template: str | None = None
    ) -> tuple[bool, DeliveryFailure | None]:
        """One request to the Messages API, and what came back. Does not record."""
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            **body,
        }
        try:
            response = await shared_client().post(
                f"{self._base()}/{self._phone_id}/messages",
                headers=self._headers(),
                json=payload,
            )
        except Exception as exc:
            # The exception type is the safe diagnostic: the message text can carry the
            # URL, and the URL carries the phone number id.
            return False, DeliveryFailure(
                code_name=_UNREACHABLE[0],
                category=_UNREACHABLE[1],
                retryable=_UNREACHABLE[2],
                reason_en=_UNREACHABLE[3],
                detail=type(exc).__name__,
                template=template,
            )
        if response.status_code >= 400:
            return False, classify_error(
                response.status_code, _error_payload(response), template=template
            )
        return True, None

    async def _send(self, to: str, body: dict, *, template: str | None = None) -> bool:
        sent, failure = await self._post(to, body, template=template)
        if not sent and failure is not None and should_retry(failure):
            logger.warning(
                "WhatsApp refused the request (%s); one more attempt", failure.log_message()
            )
            await asyncio.sleep(_RETRY_DELAY_SECONDS)
            sent, failure = await self._post(to, body, template=template)
        if not sent and failure is not None:
            self._fail(failure)
        return sent

    async def _deliver(self, text: str, frame_path: str | None, values: Mapping[str, Any]) -> bool:
        self._reset()
        if not self._token or not self._phone_id or not self._recipients:
            self._fail(
                DeliveryFailure(
                    code_name="not_configured",
                    category="config",
                    retryable=False,
                    reason_en="WhatsApp is not configured: the token, the phone number id "
                    "or the recipients are missing",
                )
            )
            return False

        if self._templates and not self._photo_template.language.strip():
            self._fail(
                DeliveryFailure(
                    code_name="not_configured",
                    category="config",
                    retryable=False,
                    reason_en="no template language is configured, and a template cannot be "
                    "sent without the language code it was approved under",
                    template=self._photo_template.name,
                )
            )
            return False

        media_id = await self._upload_image(frame_path) if frame_path else None
        delivered = True
        for recipient in self._recipients:
            if self._templates:
                template = self._photo_template if media_id else self._text_template
                sent = await self._send(
                    recipient, template.message(values, media_id=media_id), template=template.name
                )
            elif media_id:
                sent = await self._send(
                    recipient,
                    {"type": "image", "image": {"id": media_id, "caption": text[:_MAX_CAPTION]}},
                )
            else:
                sent = await self._send(
                    recipient, {"type": "text", "text": {"body": text[:_MAX_BODY]}}
                )
            delivered = delivered and sent
        return delivered

    # -- channels ---------------------------------------------------------

    async def send(self, violation: ViolationEvent) -> bool:
        from app.db.repository import camera_label

        camera_name, site_name = await camera_label(violation.camera_id)
        occurred_at = violation.occurred_at or datetime.now(UTC)
        text = render_violation_message(
            violation_type=violation.violation_type,
            camera_name=camera_name,
            site_name=site_name,
            zone=violation.zone,
            occurred_at=occurred_at,
            confidence=violation.confidence,
            violation_id=violation.violation_id,
            anchored=getattr(violation, "anchored", True),
        )
        values = {
            "alert_summary": f"مخالفة سلامة: {violation_label(violation.violation_type)}",
            "camera": camera_name,
            "zone": violation.zone,
            "site": site_name,
            "time": format_site_time(occurred_at),
            "alert_id": violation.violation_id,
        }
        return await self._deliver(text, self._resolve_frame(violation.frame_path), values)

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
        moment = occurred_at or datetime.now(UTC)
        text = render_health_message(
            kind=kind,
            camera_name=camera_name,
            site_name=site_name,
            detail=detail,
            occurred_at=moment,
        )
        summary = HEALTH_KIND_LABELS.get(kind, kind)
        if detail:
            summary = f"{summary}: {detail}"
        values = {
            "alert_summary": summary,
            "camera": camera_name,
            "zone": None,
            "site": site_name,
            "time": format_site_time(moment),
            "alert_id": None,
        }
        return await self._deliver(text, None, values)


__all__ = [
    "ALERT_PARAMETERS",
    "PHOTO_TEMPLATE_NAME",
    "TEMPLATE_BODY_AR",
    "TEXT_TEMPLATE_NAME",
    "AlertTemplate",
    "DeliveryFailure",
    "WhatsAppCloudHandler",
    "aclose_shared_client",
    "classify_error",
    "configured_recipients",
    "configured_template_setting",
    "normalize_recipient",
    "parameter_value",
    "shared_client",
    "should_retry",
    "whatsapp_configured",
]
