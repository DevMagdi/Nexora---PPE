"""A held-back alert must name the violation it belongs to.

`alert_suppressions` counted per camera, rule, reason and minute, so the console could only
say "this camera held twelve alerts back". It could not mark the row a supervisor is looking
at as "this one fired and we did not tell anyone", which is the difference between a screen
that says nothing happened and one that says it did and stayed quiet.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from sqlalchemy import select

from app.camera.manager import CameraManager
from app.core.config import settings
from app.core.detector import Detection
from app.db.models import AlertSuppression, Camera, Site, Violation
from app.db.session import AsyncSessionLocal


class AlwaysViolatingDetector:
    """One worker without a helmet, in every frame."""

    last_detect_ms = 0.0
    supported_negative_rules = frozenset({"helmet"})

    def detect(self, frame):
        return [
            Detection(
                class_id=1,
                class_name="NO-Hardhat",
                confidence=0.93,
                x1=10,
                y1=10,
                x2=60,
                y2=120,
            )
        ]


class SteadySource:
    exhausted = False
    reconnect_allowed = True

    def __init__(self) -> None:
        self.frames = np.zeros((120, 160, 3), dtype=np.uint8)

    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        await asyncio.sleep(0.002)
        return self.frames

    async def release(self) -> None:
        return None

    @property
    def is_open(self) -> bool:
        return True


@pytest.fixture
async def live_session_factory(monkeypatch):
    """The module-level session factory, bound to an engine on this test's event loop.

    The manager writes through ``app.db.session.AsyncSessionLocal``, which is created at import
    and can still hold connections from a previous test's loop; a fresh engine keeps the write
    the thing under test rather than the harness.
    """
    import os

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db import session as db_session_module

    engine = create_async_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
    monkeypatch.setattr(
        db_session_module,
        "AsyncSessionLocal",
        async_sessionmaker(engine, expire_on_commit=False),
    )
    try:
        yield
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _fresh_module_engine():
    """Release the module-level engine's connections after each test.

    ``app.db.session.engine`` is created at import and lives for the whole session, so its
    pool can still hold connections bound to a previous test's event loop. Disposing it here
    makes every test open its own, which is what the manager's writes need.
    """
    yield
    from app.db.session import engine as module_engine

    await module_engine.dispose()


@pytest.fixture
async def camera(db_session):
    site = Site(name="Plant C", kind="factory")
    db_session.add(site)
    await db_session.flush()
    row = Camera(
        id=61,
        name="Press line",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.22/live",
        site_id=site.id,
        enabled_classes=["helmet"],
        zone_mode="whole_frame",
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def test_a_held_back_alert_carries_the_violation_it_repeats(monkeypatch, camera):
    # The evidence is immediate and the cooldown long, so the first frame alerts and the next
    # ones are the repeat the product decides not to send.
    monkeypatch.setattr(settings, "VIOLATION_PERSIST_SECONDS", 0)
    monkeypatch.setattr(settings, "VIOLATION_PERSIST_FLOOR_SECONDS", 0)
    monkeypatch.setattr(settings, "ALERT_COOLDOWN_SECONDS", 600)
    monkeypatch.setattr(settings, "ALERT_REARM_SECONDS", 0)
    manager = CameraManager(AlwaysViolatingDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: SteadySource())

    assert await manager._launch_camera(
        camera.id, "rtsp", "rtsp://192.168.10.22/live", zone_mode="whole_frame"
    )
    try:
        deadline = asyncio.get_running_loop().time() + 5.0
        rows: list[AlertSuppression] = []
        while asyncio.get_running_loop().time() < deadline:
            async with AsyncSessionLocal() as session:
                rows = list((await session.execute(select(AlertSuppression))).scalars().all())
            if rows:
                break
            await asyncio.sleep(0.02)

        async with AsyncSessionLocal() as session:
            violations = list((await session.execute(select(Violation))).scalars().all())
            suppressions = list((await session.execute(select(AlertSuppression))).scalars().all())

        # The incident itself is recorded once, and the repeats are held back and counted.
        assert len(violations) == 1, [(v.id, v.violation_type) for v in violations]
        assert violations[0].violation_type == "NO-Hardhat"
        assert len(suppressions) == 1, [(s.rule, s.reason) for s in suppressions]
        held_back = suppressions[0]
        assert held_back.rule == "helmet"
        assert held_back.reason == "cooldown"
        assert held_back.suppressed >= 1
        # The link the console needs: the row, not just the camera.
        assert held_back.violation_id == violations[0].id
    finally:
        await manager.stop_camera(camera.id)


async def test_the_violation_read_reports_how_many_alerts_were_held_back(
    test_client, camera, db_session
):
    moment = datetime.now(UTC).replace(tzinfo=None)
    first = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        confidence=0.9,
        timestamp=moment,
        severity="high",
        frame_path=None,
    )
    second = Violation(
        camera_id=camera.id,
        violation_type="NO-Vest",
        confidence=0.8,
        timestamp=moment - timedelta(minutes=5),
        severity="high",
        frame_path=None,
    )
    db_session.add_all([first, second])
    await db_session.flush()
    db_session.add_all(
        [
            AlertSuppression(
                camera_id=camera.id,
                rule="helmet",
                reason="cooldown",
                bucket=moment,
                violation_id=first.id,
                suppressed=2,
            ),
            AlertSuppression(
                camera_id=camera.id,
                rule="helmet",
                reason="rearm",
                bucket=moment,
                violation_id=first.id,
                suppressed=3,
            ),
        ]
    )
    await db_session.commit()

    detail = (await test_client.get(f"/api/v1/violations/{first.id}")).json()
    assert detail["suppressed_alerts"] == 5

    other = (await test_client.get(f"/api/v1/violations/{second.id}")).json()
    # A measured zero, not "not asked": this row's alerts all went out.
    assert other["suppressed_alerts"] == 0

    listed = (await test_client.get("/api/v1/violations?page_size=50")).json()
    by_id = {item["id"]: item for item in listed["items"]}
    assert by_id[first.id]["suppressed_alerts"] == 5
    assert by_id[second.id]["suppressed_alerts"] == 0


async def test_a_suppression_written_after_a_restart_still_names_its_violation(
    monkeypatch, camera, db_session, live_session_factory
):
    """The map used to be in memory, so a restart wrote NULL for every held-back alert.

    That is the false reassurance this batch exists to remove: the console would report
    "none held back" for a violation whose alerts are being held back right now. The link is
    read from the database at write time, so a process that never saw the violation still
    knows which row it belongs to.
    """
    from app.core.violation_checker import Suppression

    moment = datetime.now(UTC).replace(tzinfo=None)
    earlier = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        confidence=0.91,
        timestamp=moment - timedelta(minutes=3),
        severity="high",
        frame_path=None,
    )
    newer = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        confidence=0.88,
        timestamp=moment - timedelta(minutes=1),
        severity="high",
        frame_path=None,
    )
    other_rule = Violation(
        camera_id=camera.id,
        violation_type="NO-Vest",
        confidence=0.8,
        timestamp=moment,
        severity="high",
        frame_path=None,
    )
    db_session.add_all([earlier, newer, other_rule])
    await db_session.commit()

    # A manager built now never saw any of those rows: this is the restart.
    manager = CameraManager(AlwaysViolatingDetector())  # type: ignore[arg-type]
    entry = type("Entry", (), {"camera_id": camera.id})()
    await manager._record_suppressions(entry, [Suppression(camera.id, "helmet", "cooldown")])

    rows = list((await db_session.execute(select(AlertSuppression))).scalars().all())
    assert len(rows) == 1
    # The newest row of the same rule, not the oldest and not the other rule's.
    assert rows[0].violation_id == newer.id


async def test_an_unlinked_row_picks_the_link_up_on_its_next_repeat(
    monkeypatch, camera, db_session, live_session_factory
):
    """A row written before this column existed is not rewritten by a migration - it is
    filled in when the same rule is held back again, from a link that is now knowable."""
    from app.core.violation_checker import Suppression

    moment = datetime.now(UTC).replace(tzinfo=None)
    violation = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        confidence=0.9,
        timestamp=moment - timedelta(minutes=2),
        severity="high",
        frame_path=None,
    )
    db_session.add(violation)
    await db_session.flush()
    db_session.add(
        AlertSuppression(
            camera_id=camera.id,
            rule="helmet",
            reason="cooldown",
            # The same minute the manager buckets into, so this is the row it finds.
            bucket=moment.replace(second=0, microsecond=0),
            violation_id=None,
            suppressed=4,
        )
    )
    await db_session.commit()

    manager = CameraManager(AlwaysViolatingDetector())  # type: ignore[arg-type]
    entry = type("Entry", (), {"camera_id": camera.id})()
    await manager._record_suppressions(entry, [Suppression(camera.id, "helmet", "cooldown")])

    rows = list((await db_session.execute(select(AlertSuppression))).scalars().all())
    assert len(rows) == 1
    assert rows[0].suppressed == 5
    assert rows[0].violation_id == violation.id
