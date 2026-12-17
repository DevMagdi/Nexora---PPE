"""Demo data for a sales demonstration, generated and labelled so it cannot be mistaken.

The dataset is built by :mod:`app.demo.plan` as plain values, drawn by
:mod:`app.demo.evidence` as cards that say what they are, and written by
:mod:`app.demo.seed` into a database that holds no tenant records of its own.

Applied with one command::

    python -m app.cli seed-demo

Removed with one command, before the installation is used for anything real::

    python -m app.cli demo-purge

The operator-facing runbook is ``docs/DEMO_RUNBOOK_AR.md``.
"""

from __future__ import annotations

from app.demo.plan import (
    DEMO_CAMERA_NAMES,
    DEMO_MARKER,
    DEMO_SEED_VERSION,
    DEMO_SITE_NAMES,
    DemoPlan,
    build_plan,
    current_shift,
)
from app.demo.seed import (
    DemoPurgeResult,
    DemoSeedRefused,
    DemoSeedResult,
    purge_demo,
    seed_demo,
)

__all__ = [
    "DEMO_CAMERA_NAMES",
    "DEMO_MARKER",
    "DEMO_SEED_VERSION",
    "DEMO_SITE_NAMES",
    "DemoPlan",
    "DemoPurgeResult",
    "DemoSeedRefused",
    "DemoSeedResult",
    "build_plan",
    "current_shift",
    "purge_demo",
    "seed_demo",
]
