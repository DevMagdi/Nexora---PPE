"""WhatsApp alerts through the Meta Cloud API.

WhatsApp is where Egyptian supervisors actually are, so it is a real channel, not an
aspiration. It is also the only channel with a bill attached: the Cloud API needs a
WhatsApp Business account, a phone number and a Meta app, and the client pays for
conversations beyond the free tier. That is why Telegram stays the default and this is
a configured option.

Four things about the Cloud API shape matter here, and three of them are easy to get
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

import os
from collections.abc import Mapping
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
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def whatsapp_configured() -> bool:
    return bool(
        settings.WHATSAPP_CLOUD_TOKEN
        and settings.WHATSAPP_PHONE_NUMBER_ID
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
# What went wrong, in the terms someone can act on
# ---------------------------------------------------------------------------

FailureCategory = Literal["template", "config", "recipient", "account", "transient"]

# Meta's error codes, grouped by who has to fix the problem. Reading `code` and
# `error_data.details` rather than the HTTP status is what Meta recommends, because a
# 400 covers everything from "wrong token" to "template paused for low quality".
# The third element is what an operator reads: what happened, in one Arabic sentence.
_ERROR_CODES: dict[int, tuple[FailureCategory, bool, str]] = {
    # The approved template and this payload are not the same shape, or it is not approved.
    132000: ("template", False, "عدد المتغيرات المرسلة لا يطابق عدد المتغيرات في القالب"),
    132001: ("template", False, "القالب غير موجود بهذه اللغة أو لم يُعتمد بعد"),
    132005: ("template", False, "نص القالب المترجم أطول من المسموح"),
    132007: ("template", False, "محتوى القالب مخالف لسياسة واتساب"),
    132012: ("template", False, "صيغة المتغيرات لا تطابق صيغة القالب"),
    132015: ("template", False, "القالب موقوف مؤقتًا بسبب جودة منخفضة، فلا يُرسل"),
    132016: ("template", False, "القالب معطّل نهائيًا بعد تكرار الإيقاف، ويلزم قالب جديد"),
    132018: ("template", False, "خطأ في التحقق من متغيرات القالب"),
    # Our own configuration: the message was never going to be accepted.
    131047: (
        "config",
        False,
        "مرت أكثر من 24 ساعة على آخر رسالة من المشرف، ولا يوجد قالب معتمد يُرسل بدلًا منها",
    ),
    131008: ("config", False, "حقل مطلوب ناقص في الطلب"),
    131009: ("config", False, "قيمة أحد الحقول غير صالحة"),
    100: ("config", False, "طلب غير صالح"),
    190: ("config", False, "توكن واتساب منتهي أو غير صالح، ويلزم تجديده"),
    # The recipient's side.
    131026: ("recipient", False, "الرقم ليس على واتساب أو نسخة واتساب عليه قديمة"),
    131050: ("recipient", False, "المستلم أوقف رسائل التسويق من هذا الرقم"),
    130403: ("recipient", False, "الرقم حظر رقم المصنع على واتساب"),
    # The business account.
    131042: ("account", False, "مشكلة في طريقة الدفع الخاصة بحساب واتساب"),
    131031: ("account", False, "حساب واتساب للأعمال موقوف أو مقيّد"),
    368: ("account", False, "حساب واتساب للأعمال مقيّد لمخالفة سياسة"),
    # Worth another attempt later.
    130429: ("transient", True, "تم الوصول إلى حد الإرسال، ويعاد بعد قليل"),
    131056: ("transient", True, "رسائل كثيرة لنفس الرقم في وقت قصير، ويعاد بعد قليل"),
    131000: ("transient", True, "خطأ غير معروف من ميتا، ويعاد"),
    131016: ("transient", True, "خدمة ميتا غير متاحة مؤقتًا، ويعاد"),
    133004: ("transient", True, "خدمة ميتا غير متاحة مؤقتًا، ويعاد"),
    131057: ("transient", True, "حساب واتساب في وضع الصيانة، ويعاد"),
}

_UNKNOWN_CODE = ("transient", True, "رفضت ميتا الرسالة بسبب غير معروف في جدول الأخطاء")
_SERVER_ERROR = ("transient", True, "خلل مؤقت في خدمة ميتا، ويعاد")
_UNREACHABLE = ("transient", True, "تعذّر الوصول إلى خدمة ميتا من هذا الخادم")


@dataclass(frozen=True)
class DeliveryFailure:
    """One refusal, in the terms the operator and the log need it."""

    category: FailureCategory
    retryable: bool
    message_ar: str
    code: int | None = None
    detail: str = ""
    http_status: int | None = None
    fbtrace_id: str | None = None
    template: str | None = None

    def log_message(self) -> str:
        """A developer line: no token, no request body, Meta's own identifiers."""
        parts = [f"category={self.category}", f"retryable={self.retryable}"]
        if self.code is not None:
            parts.append(f"code={self.code}")
        if self.http_status is not None:
            parts.append(f"http={self.http_status}")
        if self.template:
            parts.append(f"template={self.template}")
        if self.detail:
            parts.append(f"detail={self.detail[:300]}")
        if self.fbtrace_id:
            parts.append(f"fbtrace={self.fbtrace_id}")
        return " ".join(parts)

    def alert_log_message(self) -> str:
        """One line for `alert_log.error_msg`: what failed, and the code to look up."""
        code = f" (كود ميتا {self.code})" if self.code is not None else ""
        where = f"القالب {self.template}: " if self.template else ""
        return f"{where}{self.message_ar}{code}"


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
        category, retryable, message = _SERVER_ERROR
    else:
        category, retryable, message = _ERROR_CODES.get(code, _UNKNOWN_CODE)

    return DeliveryFailure(
        category=category,
        retryable=retryable,
        message_ar=message,
        code=code,
        detail=detail,
        http_status=status,
        fbtrace_id=trace,
        template=template,
    )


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
        self._recipients = configured_recipients() if recipients is None else list(recipients)
        self.frames_dir = settings.FRAMES_DIR if frames_dir is None else frames_dir
        self._version = api_version or settings.WHATSAPP_API_VERSION
        photo_name = settings.WHATSAPP_TEMPLATE_NAME if template_name is None else template_name
        language = template_language or settings.WHATSAPP_TEMPLATE_LANGUAGE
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
        # The dispatcher records a row per handler attempt; `last_error` is the reason it
        # should put there instead of a generic line, and `last_failure` is the same fact
        # with the code and the trace id for anything that wants to act on it.
        self.last_failure: DeliveryFailure | None = None
        self.last_error: str | None = None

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

    def _fail(self, failure: DeliveryFailure) -> None:
        self.last_failure = failure
        self.last_error = failure.alert_log_message()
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
        try:
            response = await shared_client().post(
                f"{self._base()}/{self._phone_id}/media",
                headers=self._headers(),
                data={"messaging_product": "whatsapp", "type": "image/jpeg"},
                files={"file": (os.path.basename(frame_path), payload, "image/jpeg")},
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

    async def _send(self, to: str, body: dict, *, template: str | None = None) -> bool:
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
            failure = DeliveryFailure(
                category=_UNREACHABLE[0],
                retryable=_UNREACHABLE[1],
                message_ar=_UNREACHABLE[2],
                detail=type(exc).__name__,
                template=template,
            )
            self._fail(failure)
            return False
        if response.status_code >= 400:
            self._fail(
                classify_error(response.status_code, _error_payload(response), template=template)
            )
            return False
        return True

    async def _deliver(self, text: str, frame_path: str | None, values: Mapping[str, Any]) -> bool:
        self.last_failure = None
        self.last_error = None
        if not self._token or not self._phone_id or not self._recipients:
            self._fail(
                DeliveryFailure(
                    category="config",
                    retryable=False,
                    message_ar="واتساب غير مهيأ: التوكن أو رقم الهاتف أو المستلم ناقص",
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
    "parameter_value",
    "shared_client",
    "whatsapp_configured",
]
