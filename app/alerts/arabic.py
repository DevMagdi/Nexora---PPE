"""Arabic text for the messages a supervisor actually reads.

Everything here is plain text on purpose: a Telegram client, an SMS gateway and a
printed report all show it the same way, and there is no markup to escape wrong. The
time is always rendered in the site's own timezone, because a timestamp that a plant
manager has to convert in his head is a timestamp he will not trust in front of an
inspector.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

# The site timezone used for every human-facing timestamp. Egypt reintroduced daylight
# saving in 2023, so this must be a real zone, never a fixed +2 offset.
SITE_TIMEZONE = "Africa/Cairo"

VIOLATION_LABELS: dict[str, str] = {
    # Not a PPE item: a place nobody may stand in. It is stored and alerted as a violation
    # because it is the same kind of record - a place, a time and a picture - and the
    # supervisor's phone should not need a second app to read it.
    "restricted_zone": "دخول منطقة محظورة",
    "restricted_zone_authorized": "دخول شخص مصرح",
    "restricted_zone_unauthorized": "دخول شخص غير مصرح",
    "restricted_zone_undetermined": "دخول — تعذّر تحديد التصريح",
    "NO-Hardhat": "بدون خوذة سلامة",
    "NO-Safety Vest": "بدون سترة عاكسة",
    "NO-Gloves": "بدون قفازات",
    "NO-Boot": "بدون حذاء سلامة",
    "NO-Goggles": "بدون نظارة واقية",
}

HEALTH_KIND_LABELS: dict[str, str] = {
    "stream_lost": "الكاميرا لا تبث فيديو",
    "stream_interrupted": "انقطع استقبال الفيديو من الكاميرا",
    "stream_restored": "عاد بث الكاميرا",
    "view_changed": "تغيّرت زاوية تصوير الكاميرا",
    "view_confirmed": "تم تأكيد زاوية التصوير",
    "clock_drift": "فرق بين ساعة الجهاز وساعة الخادم",
    "low_resolution": "دقة الفيديو الواصلة منخفضة",
}

HEALTH_ICONS: dict[str, str] = {
    "stream_lost": "🔴",
    "stream_interrupted": "🔴",
    "stream_restored": "🟢",
    "view_changed": "🟠",
    "view_confirmed": "🟢",
    "clock_drift": "🟠",
    "low_resolution": "🟠",
}

_ARABIC_MONTHS = (
    "يناير",
    "فبراير",
    "مارس",
    "أبريل",
    "مايو",
    "يونيو",
    "يوليو",
    "أغسطس",
    "سبتمبر",
    "أكتوبر",
    "نوفمبر",
    "ديسمبر",
)


def site_zone(name: str = SITE_TIMEZONE) -> ZoneInfo:
    return ZoneInfo(name)


def to_site_time(value: datetime | None) -> datetime:
    """A naive datetime is treated as UTC, which is what the database stores."""
    moment = value or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(site_zone())


def format_site_time(value: datetime | None) -> str:
    """`17 ديسمبر 2026 — 12:34 ص`, the shape an Arabic report uses."""
    moment = to_site_time(value)
    hour = moment.hour % 12 or 12
    suffix = "ص" if moment.hour < 12 else "م"
    return (
        f"{moment.day} {_ARABIC_MONTHS[moment.month - 1]} {moment.year}"
        f" — {hour}:{moment.minute:02d} {suffix}"
    )


def format_site_day(value) -> str:
    """`17 ديسمبر 2026` for a report header: no time, because no time was observed."""
    return f"{value.day} {_ARABIC_MONTHS[value.month - 1]} {value.year}"


# The first line of the alert. A restricted entry is not a PPE violation and must not be
# announced as one: the supervisor's response is different (clear the area, check who let
# them in) and the words on the phone decide which response they make.
RESTRICTED_VIOLATION_TYPE = "restricted_zone"


def violation_header(violation_type: str) -> str:
    if violation_type == "restricted_zone_unauthorized":
        return "⛔ دخول شخص غير مصرح"
    if violation_type == "restricted_zone_authorized":
        return "✅ دخول شخص مصرح"
    if violation_type == "restricted_zone_undetermined":
        return "❔ دخول — تعذّر تحديد التصريح"
    if violation_type == RESTRICTED_VIOLATION_TYPE:
        # The label already is the sentence; the zone line below it says where.
        return "⛔ دخول منطقة محظورة"
    return f"⚠️ مخالفة سلامة: {violation_label(violation_type)}"


def violation_label(violation_type: str) -> str:
    return VIOLATION_LABELS.get(violation_type, violation_type)


def _line(label: str, value: str | None) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    return f"{label}: {value}"


def render_violation_message(
    *,
    violation_type: str,
    camera_name: str,
    site_name: str | None,
    zone: str | None,
    occurred_at: datetime | None,
    confidence: float | None = None,
    violation_id: int | None = None,
    stream_note: str | None = None,
    anchored: bool = True,
) -> str:
    """The alert that lands on the supervisor's phone.

    A supervisor reading on a phone must not be told a more confident story than the screen
    tells: when the camera could not tie the box to a person, the message says so.
    """
    lines = [
        violation_header(violation_type),
        _line("المصنع", site_name),
        _line("الكاميرا", camera_name),
        _line("المنطقة", zone),
        _line("الوقت", format_site_time(occurred_at)),
        _line("الثقة", f"{round(confidence * 100)}%" if confidence is not None else None),
        _line("رقم المخالفة", str(violation_id) if violation_id else None),
        _line("ملاحظة", stream_note),
        _line(
            "تنبيه",
            None
            if anchored
            else (
                "لم يُربط هذا المربع بأي شخص في الإطار، فقد يكون خارج منطقة العمل. "
                "راجع الصورة قبل النزول إلى الموقع."
            ),
        ),
    ]
    return "\n".join(line for line in lines if line)


def render_health_message(
    *,
    kind: str,
    camera_name: str,
    site_name: str | None,
    detail: str | None,
    occurred_at: datetime | None,
) -> str:
    """A camera-health notice: the screen is not blind, and it says so."""
    title = HEALTH_KIND_LABELS.get(kind, kind)
    icon = HEALTH_ICONS.get(kind, "ℹ️")
    lines = [
        f"{icon} {title}",
        _line("المصنع", site_name),
        _line("الكاميرا", camera_name),
        _line("التفاصيل", detail),
        _line("الوقت", format_site_time(occurred_at)),
    ]
    return "\n".join(line for line in lines if line)


# Arabic counts the noun, and the noun changes with the number: one, two, three to ten,
# and eleven and above take different forms. `3 دقيقة` reads as a mistake to the plant
# manager who is the reader of every one of these messages.
_UNITS: dict[str, tuple[str, str, str, str]] = {
    "second": ("ثانية واحدة", "ثانيتان", "ثوانٍ", "ثانية"),
    "minute": ("دقيقة واحدة", "دقيقتان", "دقائق", "دقيقة"),
    "hour": ("ساعة واحدة", "ساعتان", "ساعات", "ساعة"),
    # Counted nouns the reports need. The forms are the whole phrase, because a counted noun
    # without its own number form is how "1 من المخالفات" reaches a document an inspector reads.
    "violation": ("مخالفة واحدة", "مخالفتان", "مخالفات", "مخالفة"),
    "camera": ("كاميرا واحدة", "كاميرتان", "كاميرات", "كاميرا"),
    # A head counted by the head-state rule: helmeted, bare, or unreadable. Masculine noun.
    "head": ("رأس واحد", "رأسان", "رؤوس", "رأسًا"),
}


def counted(count: int, unit: str) -> str:
    """`3 دقائق`, `دقيقتان`, `12 ثانية`: a number with the noun form it requires."""
    one, two, few, many = _UNITS[unit]
    if count == 1:
        return one
    if count == 2:
        return two
    remainder = count % 100
    if 3 <= remainder <= 10:
        return f"{count} {few}"
    return f"{count} {many}"


def format_drift(seconds: float) -> str:
    """`ساعة الجهاز متقدمة 3 دقائق و12 ثانية` — size and direction, never a raw float."""
    total = int(round(abs(seconds)))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(counted(hours, "hour"))
    if minutes:
        parts.append(counted(minutes, "minute"))
    if secs or not parts:
        parts.append(counted(secs, "second"))
    direction = "متقدمة" if seconds > 0 else "متأخرة"
    return f"ساعة الجهاز {direction} عن ساعة الخادم بـ {' و'.join(parts)}"


def format_duration(seconds: float) -> str:
    total = int(max(0, round(seconds)))
    if total < 60:
        return counted(total, "second")
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return (
            counted(minutes, "minute")
            if not secs
            else (f"{counted(minutes, 'minute')} و{counted(secs, 'second')}")
        )
    hours, minutes = divmod(minutes, 60)
    return (
        counted(hours, "hour")
        if not minutes
        else (f"{counted(hours, 'hour')} و{counted(minutes, 'minute')}")
    )


__all__ = [
    "HEALTH_ICONS",
    "HEALTH_KIND_LABELS",
    "RESTRICTED_VIOLATION_TYPE",
    "SITE_TIMEZONE",
    "VIOLATION_LABELS",
    "counted",
    "format_drift",
    "format_duration",
    "format_site_time",
    "render_health_message",
    "render_violation_message",
    "site_zone",
    "to_site_time",
    "violation_header",
    "violation_label",
]
