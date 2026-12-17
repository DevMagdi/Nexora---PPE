"""The runbook and the generator, checked against each other.

The runbook is the only thing an operator reads, and it quotes facts that live in code: the
tenant's identifiers, the areas the cameras watch, the shifts, the distances per lens and the
commands. A number that drifts between the two is worse than a missing one, because somebody
stands at it in front of a client. So every quoted value is asserted here.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.demo.plan import (
    DEMO_CAMERAS,
    DEMO_TENANT,
    SITE_MARKER_SUFFIX,
)
from app.reports.shift import SHIFTS
from scripts.ppe_pixel_budget import (
    frame_fraction,
    letterbox_scale,
    table,
)

# The share of the picture a person fills at the target size, computed rather than remembered.
TARGET_SHARE = round(frame_fraction(150 / letterbox_scale(1920, 1080), 1080) * 100)

RUNBOOK = Path(__file__).resolve().parents[2] / "docs" / "DEMO_RUNBOOK_AR.md"


def _text() -> str:
    return RUNBOOK.read_text(encoding="utf-8")


def test_the_runbook_quotes_the_tenant_the_seed_writes():
    text = _text()
    for key in (
        "company",
        "tax_registration",
        "commercial_registry_factory",
        "commercial_registry_store",
        "landline_factory",
        "landline_store",
        "mobile",
    ):
        assert DEMO_TENANT[key] in text, f"the runbook no longer quotes {key}"


def test_the_runbook_names_the_sites_and_their_areas():
    text = _text()
    assert SITE_MARKER_SUFFIX.strip() in text
    for place in ("العاشر من رمضان", "برج العرب"):
        assert place in text, f"the runbook no longer places the tenant in {place}"
    for camera in DEMO_CAMERAS:
        head = camera.name.split(" — ")[0]
        assert head in text, f"the runbook no longer names {head}"


ZONE_SENTENCE_MARKER = "المناطق بأسماء المكان الحقيقية"


def _zone_sentence() -> str:
    """The one sentence that lists the tenant's areas, from its marker to its full stop."""
    text = _text()
    start = text.index(ZONE_SENTENCE_MARKER)
    return text[start : text.index(".", start)]


def test_the_runbook_zone_sentence_is_exactly_the_tenants_zones():
    """Read the sentence, not the document.

    Asserting that each name appears somewhere in the runbook passed while the sentence listed
    seven areas for a tenant with five, because the two repeated names were also present. The
    claim is about this sentence, so the test is about this sentence: every area the tenant has
    appears in it exactly once, no area is repeated, and no area is named that does not exist.
    """
    sentence = _zone_sentence()
    names = {zone.name for camera in DEMO_CAMERAS for zone in camera.zones}
    for name in names:
        assert sentence.count(name) == 1, f"{name} appears {sentence.count(name)} times"
    quoted = re.findall(r"«([^»]+)»", sentence)
    assert len(quoted) == len(set(quoted)), f"an area is listed twice: {quoted}"
    assert set(quoted) <= names, (
        f"the runbook names an area the tenant does not have: {set(quoted) - names}"
    )


def test_the_runbook_quotes_the_shifts_the_product_defines():
    text = _text()
    for shift in SHIFTS.values():
        # The runbook names the shift the way the screen does, without the "الوردية" prefix.
        assert shift.label.replace("الوردية ", "") in text, shift.key
    assert "08:00–16:00" in text
    assert "16:00–24:00" in text
    assert "00:00–08:00" in text


def test_the_runbook_quotes_the_distances_the_script_computes():
    text = _text()
    for row in table():
        assert f"{row['lens_mm']:g} مم" in text, row["lens_mm"]
        assert f"{row['distance_target_m']:.1f} م" in text, row["lens_mm"]


def test_the_runbook_names_commands_that_exist():
    text = _text()
    for command in ("python -m app.cli seed-demo", "python -m app.cli demo-purge"):
        assert command in text
    assert "scripts.ppe_pixel_budget" in text
    assert "docs/VALIDATION_REPORT.md" in text


def test_the_runbook_keeps_the_two_operating_limits_the_product_enforces():
    text = _text()
    assert "960×540" in text  # STREAM_MIN_WIDTH/HEIGHT
    assert "8 ثواني" in text  # VIOLATION_PERSIST_SECONDS
    assert "60 ثانية" in text  # ALERT_COOLDOWN_SECONDS


def test_the_runbook_eye_rule_is_the_share_the_script_computes():
    """The one number an operator uses in the field, checked as a number.

    It used to say "a seventh of the picture height", which is 154 px in frame and 51 px at the
    model input: the rule accepted exactly the framing the section exists to prevent. A string
    assertion on "42%" passed while the operational line said something else, so this test
    reads the rule and the fraction together.
    """
    text = _text()
    assert TARGET_SHARE == 42
    assert f"{TARGET_SHARE}%" in text
    assert "40% من ارتفاع الصورة" in text, "the go/no-go rule must state the share"
    for wrong in ("سُبع", "سبع ارتفاع", "رُبع ارتفاع", "ثلث ارتفاع"):
        assert wrong not in text, f"the runbook still carries a rule of {wrong}"


def test_the_runbook_does_not_repeat_the_substream_size_claim():
    """The substream costs detail, not size: both paths resample to 640 px across."""
    text = _text()
    assert "بيصغّر الشخص لنحو ثلث حجمه" not in text
    assert "مابيصغّرش الشخص عند مدخل الموديل" in text
