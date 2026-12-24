from __future__ import annotations

import struct
import wave
from pathlib import Path

import pytest

from app.core.alert_sounds import (
    ALERT_SOUNDS,
    DEFAULT_ALERT_SOUNDS,
    EXTRA_ALERT_TYPES,
    SOUND_URL_PREFIX,
    SoundOverride,
    alert_type_catalogue,
    alert_type_keys,
    builtin_choice,
    resolve_alert_sound,
    sound_catalogue,
    validate_sound,
)

SOUND_DIR = Path(__file__).resolve().parents[2] / "frontend" / "public" / "sounds"


def _read_wav(name: str) -> tuple[int, list[int]]:
    with wave.open(str(SOUND_DIR / name), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        rate = handle.getframerate()
        frames = handle.getnframes()
        raw = handle.readframes(frames)
    return rate, list(struct.unpack(f"<{len(raw) // 2}h", raw))


def test_every_alert_type_has_its_own_builtin_default():
    keys = alert_type_keys()
    assert keys, "the detector vocabulary must produce at least one alert type"
    for key in keys:
        assert key in DEFAULT_ALERT_SOUNDS, f"{key} has no built-in default sound"
        assert DEFAULT_ALERT_SOUNDS[key] in ALERT_SOUNDS
    # Mo's requirement: a missing helmet and a missing vest must not sound alike. It is a
    # requirement about telling one PPE rule from another, so it is stated over the PPE
    # rules; a non-PPE alert type (a restricted-area entry) shares the loudest built-in
    # sound on purpose rather than adding a sixth file nobody has heard on a site yet.
    ppe_keys = [key for key in keys if key not in EXTRA_ALERT_TYPES]
    assert len(set(DEFAULT_ALERT_SOUNDS[key] for key in ppe_keys)) == len(ppe_keys)


def test_catalogue_labels_are_complete_and_ordered():
    catalogue = alert_type_catalogue()
    assert [item["key"] for item in catalogue] == alert_type_keys()
    for item in catalogue:
        if item["key"] in EXTRA_ALERT_TYPES:
            # Not a PPE item, so it is not named after one: "دخول منطقة محظورة", not
            # "بدون دخول منطقة محظورة".
            assert item["label_ar"] and item["label_en"]
        else:
            assert item["label_ar"].startswith("بدون ")
            assert item["label_en"].startswith("No ")
        assert item["default_sound"] in ALERT_SOUNDS


def test_sound_catalogue_points_at_served_files():
    for item in sound_catalogue():
        assert item["url"] == f"{SOUND_URL_PREFIX}/{ALERT_SOUNDS[item['key']]['file']}"
        assert item["label_ar"] and item["label_en"] and item["description_ar"]


def test_every_sound_file_exists_and_is_audible():
    """A catalogue entry without a real, non-silent WAV is a broken promise."""
    for key, config in ALERT_SOUNDS.items():
        path = SOUND_DIR / config["file"]
        assert path.is_file(), f"{key} has no generated file at {path}"
        rate, samples = _read_wav(config["file"])
        assert rate >= 16_000
        assert 0.15 < len(samples) / rate < 2.0, f"{key} is an implausible alert length"
        peak = max(abs(value) for value in samples)
        assert peak > 8_000, f"{key} is silent or nearly silent"


def test_sound_files_are_distinct():
    """Two alert types that sound identical defeat the whole feature."""
    fingerprints = set()
    for config in ALERT_SOUNDS.values():
        _, samples = _read_wav(config["file"])
        fingerprints.add((len(samples), sum(abs(value) for value in samples)))
    assert len(fingerprints) == len(ALERT_SOUNDS)


def test_builtin_choice_is_the_documented_default():
    choice = builtin_choice("NO-Hardhat")
    assert choice.sound == DEFAULT_ALERT_SOUNDS["NO-Hardhat"]
    assert choice.enabled is True
    assert choice.source == "builtin"


def test_site_override_beats_the_builtin_default():
    overrides = [
        SoundOverride(scope="site", site_id=7, alert_type="NO-Hardhat", sound="beep", enabled=True)
    ]
    choice = resolve_alert_sound("NO-Hardhat", site_id=7, overrides=overrides)
    assert (choice.sound, choice.source, choice.enabled) == ("beep", "site", True)
    # The same override must not leak to another site.
    other = resolve_alert_sound("NO-Hardhat", site_id=8, overrides=overrides)
    assert other.source == "builtin"
    assert other.sound == DEFAULT_ALERT_SOUNDS["NO-Hardhat"]


def test_camera_override_beats_the_site_and_only_for_that_camera():
    overrides = [
        SoundOverride(scope="site", site_id=7, alert_type="NO-Hardhat", sound="beep", enabled=True),
        SoundOverride(
            scope="camera", camera_id=11, alert_type="NO-Hardhat", sound="pulse", enabled=True
        ),
    ]
    camera = resolve_alert_sound("NO-Hardhat", camera_id=11, site_id=7, overrides=overrides)
    assert (camera.sound, camera.source) == ("pulse", "camera")
    neighbour = resolve_alert_sound("NO-Hardhat", camera_id=12, site_id=7, overrides=overrides)
    assert (neighbour.sound, neighbour.source) == ("beep", "site")


def test_tenant_default_beats_the_builtin_default():
    overrides = [
        SoundOverride(scope="default", alert_type="NO-Hardhat", sound="alarm", enabled=True)
    ]
    choice = resolve_alert_sound("NO-Hardhat", camera_id=3, site_id=9, overrides=overrides)
    assert (choice.sound, choice.source) == ("alarm", "default")


def test_a_muted_scope_stays_muted_even_when_the_scope_above_plays():
    overrides = [
        SoundOverride(scope="site", site_id=7, alert_type="NO-Hardhat", sound="beep", enabled=True),
        SoundOverride(
            scope="camera", camera_id=11, alert_type="NO-Hardhat", sound="beep", enabled=False
        ),
    ]
    camera = resolve_alert_sound("NO-Hardhat", camera_id=11, site_id=7, overrides=overrides)
    assert camera.enabled is False
    assert camera.source == "camera"


def test_one_alert_type_never_changes_another():
    overrides = [
        SoundOverride(scope="site", site_id=7, alert_type="NO-Hardhat", sound="pulse", enabled=True)
    ]
    helmet = resolve_alert_sound("NO-Hardhat", site_id=7, overrides=overrides)
    vest = resolve_alert_sound("NO-Safety Vest", site_id=7, overrides=overrides)
    assert helmet.sound == "pulse"
    assert vest.sound == DEFAULT_ALERT_SOUNDS["NO-Safety Vest"]
    assert vest.sound != helmet.sound


def test_unknown_alert_type_and_sound_are_rejected():
    with pytest.raises(ValueError):
        resolve_alert_sound("NO-Helmet", overrides=[])
    with pytest.raises(ValueError):
        validate_sound("airhorn")
