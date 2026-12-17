"""The copies of the demo dataset that cannot import the generator, checked against it.

The dataset is stated in Python and read by the console's tests through a checked-in JSON
export, the same way the role catalogue is. A comment asking the next person to keep the two
in step does not fail a build; this test does, and so does the console-side test beside the
fixture.
"""

from __future__ import annotations

import json

from app.demo.plan import build_plan
from scripts.export_demo_dataset import FIXTURE_ANCHOR, TARGET, payload


def test_the_export_the_console_is_checked_against_is_current():
    assert json.loads(TARGET.read_text(encoding="utf-8")) == payload()


def test_the_exported_counts_are_the_generated_counts():
    exported = json.loads(TARGET.read_text(encoding="utf-8"))
    plan = build_plan(FIXTURE_ANCHOR)
    assert exported["counts"]["violations"] == len(plan.violations)
    assert exported["counts"]["open_violations"] == plan.open_violations
    assert exported["counts"]["cameras"] == len(plan.cameras)
    assert exported["digest"] == plan.digest()
    assert exported["anchor"] == plan.anchor.isoformat()


def test_every_rule_the_dataset_uses_is_in_the_exported_catalogue():
    """A rule the console has no label for renders as "فئة غير مدعومة" on the client's screen."""
    exported = json.loads(TARGET.read_text(encoding="utf-8"))
    catalogue = {rule["key"]: rule for rule in exported["rules"]}
    plan = build_plan(FIXTURE_ANCHOR)
    used = {camera.rules for camera in plan.cameras}
    for rules in used:
        for key in rules:
            assert key in catalogue
    negatives = {rule["negative"] for rule in exported["rules"]}
    assert {row.rule for row in plan.violations} <= negatives
