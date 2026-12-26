"""Write the demo dataset the console's tests are checked against.

The dataset's shape is stated twice: once in Python, where it is generated, and once in the
console, where a rule key or a class name it does not know would render as "فئة غير مدعومة".
A comment asking the next person to keep the two in step does not fail a build; this export
plus a test on each side does.

Run it when ``app/demo/plan.py`` changes, as a module so the repository root is importable:

    python -m scripts.export_demo_dataset

The file is then passed through the console's own formatter, because `prettier --check .` is a
gate in the frontend stage and Prettier lays short arrays out on one line. The drift test
compares parsed JSON, so the layout is not part of the contract; the format check is.

tests/unit/test_demo_dataset_drift.py fails until the checked-in export matches the generator,
and frontend/tests/unit/demoDataset.drift.test.ts fails if the dataset names a rule, a class,
a site kind or a zone kind the console cannot render.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from app.alerts.arabic import VIOLATION_LABELS
from app.core.alert_sounds import alert_type_catalogue
from app.core.ppe import PPE_CLASSES
from app.demo.plan import (
    DEMO_MARKER,
    DEMO_SEED_VERSION,
    DEMO_TENANT,
    EVIDENCE_PREFIX,
    LOCATION_MARKER_SUFFIX,
    SITE_MARKER_SUFFIX,
    build_plan,
)
from app.reports.shift import SHIFTS

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "frontend" / "tests" / "fixtures" / "demo-dataset.json"

# A fixed clock, because a fixture that moves is not a fixture. The seed itself defaults to
# the moment of the run; this value only exists so the checked-in file is stable.
FIXTURE_ANCHOR = datetime(2026, 12, 17, 21, 18)


def payload() -> dict[str, object]:
    plan = build_plan(FIXTURE_ANCHOR)
    return {
        "version": DEMO_SEED_VERSION,
        "anchor": plan.anchor.isoformat(),
        "digest": plan.digest(),
        "marker": DEMO_MARKER,
        "site_marker_suffix": SITE_MARKER_SUFFIX,
        "location_marker_suffix": LOCATION_MARKER_SUFFIX,
        "evidence_prefix": EVIDENCE_PREFIX,
        # Invented on purpose: the formats are the real Egyptian ones, the numbers are not.
        "tenant": {**DEMO_TENANT, "demo": True},
        "sites": [
            {"name": site.name, "kind": site.kind, "location": site.location} for site in plan.sites
        ],
        "cameras": [
            {
                "name": camera.name,
                "site": plan.sites[camera.site_index].name,
                "source_type": "rtsp",
                "rules": list(camera.rules),
                "zones": [{"name": zone.name, "kind": zone.kind} for zone in camera.zones],
            }
            for camera in plan.cameras
        ],
        "rules": [
            {
                "key": key,
                "positive": config["positive"],
                "negative": config["negative"],
                "label_ar": config["label_ar"],
                "violation_label_ar": VIOLATION_LABELS.get(config["negative"], config["negative"]),
            }
            for key, config in PPE_CLASSES.items()
        ],
        "shifts": [{"key": shift.key, "label": shift.label} for shift in SHIFTS.values()],
        # Every violation type the API can store, in the order the alert catalogue lists them.
        # The console labels an event row from this list: a type it does not know used to reach
        # an operator as «فئة غير مدعومة», so the console's test compares its own label table
        # with these keys and fails the build when one is added here and not there.
        "alert_types": alert_type_catalogue(),
        "counts": {
            "sites": len(plan.sites),
            "cameras": len(plan.cameras),
            "zones": sum(len(camera.zones) for camera in plan.cameras),
            "violations": len(plan.violations),
            "open_violations": plan.open_violations,
            "with_evidence": plan.with_evidence,
            "health_events": len(plan.health_events),
        },
    }


def _prettier() -> None:
    """Lay the file out the way the console's format gate expects, when node is available."""
    try:
        completed = subprocess.run(
            ["npx", "--no-install", "prettier", "--write", str(TARGET)],
            cwd=ROOT / "frontend",
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"prettier not run ({type(exc).__name__}); run it yourself in frontend/")
        return
    if completed.returncode != 0:
        print("prettier could not format the export; run `npx prettier --write` in frontend/")


def main() -> int:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(payload(), ensure_ascii=False, indent=2) + "\n"
    TARGET.write_text(body, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    _prettier()
    return 0


if __name__ == "__main__":
    sys.exit(main())
