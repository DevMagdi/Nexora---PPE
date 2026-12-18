"""The install kit's numbers are the code's numbers, or the kit is wrong.

Three documents tell an installer what the system can do: the placement rule (what a camera
has to deliver), the install sequence (which rules can fire), and the handover the
commissioning script writes. Each one restates a number that lives in code, and a document
that drifts from the code is worse than no document: somebody stands in front of a client
with it.

These tests read the documents and compare them with the modules that own the values.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.core.ppe import SHIPPED_MODEL_CLASSES, capability_report
from scripts import ppe_pixel_budget as budget

DOCS = Path(__file__).resolve().parents[2] / "docs"
PLACEMENT_EN = DOCS / "CAMERA_PLACEMENT.md"
PLACEMENT_AR = DOCS / "CAMERA_PLACEMENT_AR.md"
INSTALL_KIT = DOCS / "INSTALL_KIT_AR.md"
RUNBOOK = DOCS / "OPERATOR_RUNBOOK_AR.md"
DRY_RUN = DOCS / "install-kit" / "DRY_RUN.md"


def test_the_kit_files_exist():
    for path in (PLACEMENT_EN, PLACEMENT_AR, INSTALL_KIT, RUNBOOK, DRY_RUN):
        assert path.is_file(), f"{path} is missing from the kit"
        assert path.stat().st_size > 1500, f"{path} is too thin to be a page an installer uses"


def test_the_target_size_is_the_same_number_in_both_frames():
    """150 px at the model input is 40% of a 1080p frame, and the page says both."""
    scale = budget.letterbox_scale(1920, 1080)
    source_px = budget.TARGET_PX / scale
    assert round(source_px) == 450
    assert 0.40 <= source_px / 1080 <= 0.42

    text = PLACEMENT_EN.read_text(encoding="utf-8")
    assert "150 px" in text and "40% of the picture height" in text
    assert "450 px" in text
    arabic = PLACEMENT_AR.read_text(encoding="utf-8")
    assert "١٥٠ بكسل" in arabic and "٤٠٪" in arabic


def test_the_lens_table_matches_the_pixel_budget_script():
    """Every distance in the placement page is one the script produces."""
    rows = budget.table()
    text = PLACEMENT_EN.read_text(encoding="utf-8")
    for row in rows:
        target = f"{row['distance_target_m']:.1f} m"
        weak = f"{row['distance_weak_m']:.1f} m"
        assert target in text, f"{row['lens_mm']} mm target distance {target} missing from the page"
        assert weak in text, f"{row['lens_mm']} mm weak distance {weak} missing from the page"


def test_the_dead_rules_in_the_documents_are_the_ones_the_weights_produce():
    """Both checkpoints, because the kit has to state the one the site actually runs.

    The default checkpoint can raise every rule; the October fallback cannot raise three of
    them and cannot display two. A kit that prints only the fallback's list tells an installer
    on the default model that working rules are dead.
    """
    from app.core.ppe import PRODUCT_MODEL_CLASSES

    default = capability_report(PRODUCT_MODEL_CLASSES)
    fallback = capability_report(SHIPPED_MODEL_CLASSES)
    assert default["rules_that_cannot_alert"] == []
    assert fallback["rules_that_cannot_alert"] == ["gloves", "boots", "goggles"]
    assert fallback["rules_that_cannot_display"] == ["boots", "goggles"]

    kit = INSTALL_KIT.read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)\n```", kit, re.DOTALL)
    payloads = [json.loads(block) for block in blocks if "rules_that_cannot_alert" in block]
    assert payloads, "the install kit must carry the capability blocks an installer reads"
    assert any(
        payload["rules_that_cannot_alert"] == default["rules_that_cannot_alert"]
        and payload["missing_product_classes"] == default["missing_product_classes"]
        for payload in payloads
    ), "the kit must state what the default checkpoint can do"
    assert any(
        payload["rules_that_cannot_alert"] == fallback["rules_that_cannot_alert"]
        and payload["rules_that_cannot_display"] == fallback["rules_that_cannot_display"]
        and payload["missing_product_classes"] == fallback["missing_product_classes"]
        for payload in payloads
    ), "the kit must state what the October fallback cannot do"

    # The distinction has to be said in words as well, in both places an installer reads.
    for text in (kit, RUNBOOK.read_text(encoding="utf-8")):
        assert "قفازات" in text and "حذاء" in text and "نظارات" in text


def test_the_install_kit_names_files_that_exist():
    """A sequence that tells an installer to copy a unit that is not there is a call-out."""
    kit = INSTALL_KIT.read_text(encoding="utf-8")
    for referenced, path in (
        ("deploy/systemd/nexora-api.service", "deploy/systemd/nexora-api.service"),
        ("deploy/systemd/nexora-caddy.service", "deploy/systemd/nexora-caddy.service"),
        ("scripts/setup_onprem.py", "scripts/setup_onprem.py"),
        ("scripts.commission_site", "scripts/commission_site.py"),
    ):
        assert referenced in kit, f"the kit must name {referenced}"
        assert (DOCS.parent / path).is_file(), f"{path} does not exist"


def test_the_dry_run_record_does_not_claim_the_compose_path_was_executed():
    text = DRY_RUN.read_text(encoding="utf-8")
    assert "Described only" in text or "described only" in text
    assert "Docker" in text
    assert "local RTSP server" in text
    # The record must state the substitute honestly rather than implying a site camera.
    assert "not a site camera" in text
