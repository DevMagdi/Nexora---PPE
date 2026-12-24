"""The alert-sound catalogue and its resolution order.

Every alert the detector raises already has a type — the negative class name of
the violated rule, exactly the value stored on a violation and published by the
API. This module gives each of those types a sound, and resolves which sound is
actually played for one camera by walking the override chain:

    camera override  →  site override  →  tenant default  →  built-in default

Nothing here touches detection. The alert types come from ``PPE_CLASSES``, so a
rule that exists is an alert type that can have a sound.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from app.core.ppe import PPE_CLASSES

SOUND_URL_PREFIX = "/sounds"

# Sounds are synthesised by scripts/generate_alert_sounds.py into
# frontend/public/sounds and served beside the SPA. Free and open by
# construction: no third-party audio asset is shipped.
ALERT_SOUNDS: dict[str, dict[str, str]] = {
    "chime": {
        "label_ar": "نغمة صاعدة",
        "label_en": "Rising chime",
        "file": "chime.wav",
        "description_ar": "نغمتان صاعدتان قصيرتان — مناسبة للتنبيه المتكرر غير الحرج.",
    },
    "beep": {
        "label_ar": "صفير ثلاثي",
        "label_en": "Triple beep",
        "file": "beep.wav",
        "description_ar": "ثلاث صفرات قصيرة متساوية — واضحة في الضوضاء الصناعية.",
    },
    "siren": {
        "label_ar": "إنذار صاعد",
        "label_en": "Rising siren",
        "file": "siren.wav",
        "description_ar": "إنذار ممتد صاعد — للأخطار التي تحتاج انتباهًا فوريًا.",
    },
    "pulse": {
        "label_ar": "نبض منخفض",
        "label_en": "Low pulse",
        "file": "pulse.wav",
        "description_ar": "ثلاث نبضات منخفضة — لا تختلط بأصوات الورشة العالية.",
    },
    "alarm": {
        "label_ar": "إنذار متناوب",
        "label_en": "Alternating alarm",
        "file": "alarm.wav",
        "description_ar": "نغمتان متبادلتان حادتان — أقوى تنبيه في القائمة.",
    },
}

# A distinct built-in default per alert type, so a helmet alert never sounds
# like a vest alert before anyone configures anything.
DEFAULT_ALERT_SOUNDS: dict[str, str] = {
    # Entry into a restricted area is the one alert where somebody is somewhere they must not
    # be: it gets the loudest built-in sound rather than sharing one with a PPE rule.
    "restricted_zone": "alarm",
    # An authorised entry is recorded, not shouted: the quiet chime, and an operator who
    # wants silence can mute this type alone in the sound settings.
    "restricted_zone_authorized": "chime",
    # The four verdicts of one zone are the sounds an operator must never confuse with each
    # other, so they hold four different built-in sounds even though the catalogue is shared
    # with the PPE rules.
    "restricted_zone_unauthorized": "siren",
    "restricted_zone_undetermined": "pulse",
    "NO-Hardhat": "siren",
    "NO-Safety Vest": "chime",
    "NO-Gloves": "beep",
    "NO-Boot": "pulse",
    "NO-Goggles": "alarm",
}

# Alert types the detector emits today. Kept derived rather than hand-listed so
# a rule and its alert type cannot drift apart.
DETECTOR_ALERT_TYPES: tuple[str, ...] = tuple(config["negative"] for config in PPE_CLASSES.values())

# Alert types that are not a PPE class live here: one entry of
# {violation_type: (label_ar, label_en)} and every consumer (API, settings
# screen, live player) picks it up with no other change.
#
# It is empty on purpose. Work zones (app/core/zones.py) decide whether a PPE
# violation counts at all — work/ignore polygons, whole_frame or silent per
# camera — and never emit a violation type of their own, so there is no zone
# alert to give a sound to. Adding one here before the detection path emits it
# would put a sound in front of an operator for an alert that can never fire,
# which is the same reason the settings screen disables rules the loaded
# checkpoint does not export.
EXTRA_ALERT_TYPES: dict[str, tuple[str, str]] = {
    # A restricted zone (app/core/restricted.py): any person inside it is the event, whatever
    # they are wearing. It is not a PPE class, so it is named here and nowhere else.
    "restricted_zone": ("دخول منطقة محظورة", "Restricted area entry"),
    "restricted_zone_authorized": ("دخول شخص مصرح", "Authorised entry"),
    "restricted_zone_unauthorized": ("دخول شخص غير مصرح", "Unauthorised entry"),
    "restricted_zone_undetermined": (
        "دخول — تعذّر تحديد التصريح",
        "Entry, authorisation undetermined",
    ),
}

SCOPES = ("default", "site", "camera")


@dataclass(frozen=True)
class SoundOverride:
    """One stored choice, already flattened out of the database row."""

    scope: str
    alert_type: str
    sound: str
    enabled: bool
    site_id: int | None = None
    camera_id: int | None = None


@dataclass(frozen=True)
class SoundChoice:
    sound: str
    enabled: bool
    source: str  # camera | site | default | builtin


def alert_type_keys() -> list[str]:
    return [*DETECTOR_ALERT_TYPES, *EXTRA_ALERT_TYPES]


def _alert_type_label(alert_type: str) -> tuple[str, str]:
    for config in PPE_CLASSES.values():
        if config["negative"] == alert_type:
            return f"بدون {config['label_ar']}", f"No {config['label_en']}"
    if alert_type in EXTRA_ALERT_TYPES:
        return EXTRA_ALERT_TYPES[alert_type]
    raise ValueError("Unsupported alert type")


def alert_type_catalogue() -> list[dict[str, str]]:
    items = []
    for alert_type in alert_type_keys():
        label_ar, label_en = _alert_type_label(alert_type)
        items.append(
            {
                "key": alert_type,
                "label_ar": label_ar,
                "label_en": label_en,
                "default_sound": DEFAULT_ALERT_SOUNDS[alert_type],
            }
        )
    return items


def sound_catalogue() -> list[dict[str, str]]:
    return [
        {
            "key": key,
            "label_ar": config["label_ar"],
            "label_en": config["label_en"],
            "description_ar": config["description_ar"],
            "url": f"{SOUND_URL_PREFIX}/{config['file']}",
        }
        for key, config in ALERT_SOUNDS.items()
    ]


def validate_alert_type(value: str) -> str:
    if value not in alert_type_keys():
        raise ValueError("Unsupported alert type")
    return value


def validate_sound(value: str) -> str:
    if value not in ALERT_SOUNDS:
        raise ValueError("Unsupported alert sound")
    return value


def builtin_choice(alert_type: str) -> SoundChoice:
    return SoundChoice(
        sound=DEFAULT_ALERT_SOUNDS[validate_alert_type(alert_type)],
        enabled=True,
        source="builtin",
    )


def resolve_alert_sound(
    alert_type: str,
    *,
    camera_id: int | None = None,
    site_id: int | None = None,
    overrides: Iterable[SoundOverride] = (),
) -> SoundChoice:
    """Resolve the sound played for one alert type on one camera.

    A camera override wins, then the camera's site, then the tenant default,
    then the built-in default. ``enabled`` travels with the winning choice: a
    muted camera stays muted even when its site plays a sound.
    """
    validate_alert_type(alert_type)
    rows = [row for row in overrides if row.alert_type == alert_type]

    if camera_id is not None:
        for row in rows:
            if row.scope == "camera" and row.camera_id == camera_id:
                return SoundChoice(
                    sound=validate_sound(row.sound), enabled=row.enabled, source="camera"
                )
    if site_id is not None:
        for row in rows:
            if row.scope == "site" and row.site_id == site_id:
                return SoundChoice(
                    sound=validate_sound(row.sound), enabled=row.enabled, source="site"
                )
    for row in rows:
        if row.scope == "default":
            return SoundChoice(
                sound=validate_sound(row.sound), enabled=row.enabled, source="default"
            )
    return builtin_choice(alert_type)
