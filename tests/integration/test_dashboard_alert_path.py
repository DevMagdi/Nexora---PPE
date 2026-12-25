"""The dashboard alert path, end to end, with no external service in it.

The dashboard is the alert. Telegram and WhatsApp are fan-out on top of it, so this is
the path that has to be beyond doubt: a sustained violation becomes exactly one row,
carrying its evidence frame and the work zone it happened in, at the time it happened,
readable through the API the console uses.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import cv2
import numpy as np
from sqlalchemy import select

from app.camera.manager import CameraManager
from app.core.config import settings
from app.core.detector import DANGER_BGR, Detection
from app.core.zones import Zone
from app.db.models import AlertLog, Camera, Violation

# A hang guard, not a timing assumption: a loaded runner can take seconds to emit the first
# frame, and the assertion below is about one incident, not about how long the machine took.
INCIDENT_WAIT_SECONDS = 30


class ZoneViolationDetector:
    """A person with no helmet, standing inside the work zone, on every frame."""

    def __init__(self) -> None:
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        return [
            Detection(0, "Person", 0.95, 10, 10, 100, 90),
            Detection(2, "NO-Hardhat", 0.93, 20, 20, 50, 45, DANGER_BGR),
        ]


class RepeatingSource:
    def __init__(self) -> None:
        self.released = False

    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        await asyncio.sleep(0.02)
        return np.zeros((96, 128, 3), dtype=np.uint8)

    async def release(self) -> None:
        self.released = True


async def test_a_sustained_violation_is_one_dashboard_row_with_its_frame_and_zone(
    test_client, db_session, monkeypatch, tmp_path
):
    import app.db.session as database

    monkeypatch.setattr(
        database,
        "AsyncSessionLocal",
        __import__("sqlalchemy.ext.asyncio").ext.asyncio.async_sessionmaker(
            db_session.bind, expire_on_commit=False
        ),
    )
    monkeypatch.setattr(settings, "FRAMES_DIR", str(tmp_path / "evidence"))
    # The persistence window and the re-arm are exercised without waiting eight seconds;
    # the re-arm itself is tested directly in the checker tests.
    monkeypatch.setattr(settings, "VIOLATION_PERSIST_SECONDS", 0)
    monkeypatch.setattr(settings, "VIOLATION_PERSIST_FLOOR_SECONDS", 0)
    monkeypatch.setattr(settings, "ALERT_COOLDOWN_SECONDS", 1)

    camera = Camera(
        name="بوابة خط التعبئة",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        is_active=True,
        zone_mode="silent",
    )
    db_session.add(camera)
    await db_session.commit()

    source = RepeatingSource()
    manager = CameraManager(ZoneViolationDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_args: source)
    started = await manager.start_camera(
        camera.id,
        "rtsp",
        camera.source_uri,
        ["helmet"],
        zones=[
            Zone(
                kind="work",
                polygon=((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
                name="خط التعبئة",
            )
        ],
        zone_mode="silent",
    )
    assert started
    # Poll for the incident instead of sleeping a fixed interval. A slow enough runner emits no
    # frame in two seconds - startup alone can take three - and then "one incident, one row"
    # fails for a reason that has nothing to do with the pipeline. The bound is a hang guard.
    deadline = time.monotonic() + INCIDENT_WAIT_SECONDS
    while time.monotonic() < deadline:
        db_session.expire_all()
        rows = list((await db_session.execute(select(Violation))).scalars().all())
        if rows:
            break
        await asyncio.sleep(0.05)
    await manager.stop()

    db_session.expire_all()
    rows = (await db_session.execute(select(Violation))).scalars().all()
    # One incident, one row: the alert does not repeat for every frame of the same incident.
    assert len(rows) == 1, [row.violation_type for row in rows]
    row = rows[0]
    assert row.violation_type == "NO-Hardhat"
    assert row.zone == "خط التعبئة"
    assert row.confidence >= 0.9
    assert row.timestamp is not None

    # The evidence frame exists on disk and is a real JPEG, not a path to nothing.
    frame_path = Path(settings.FRAMES_DIR) / (row.frame_path or "")
    assert frame_path.is_file(), row.frame_path
    decoded = cv2.imread(str(frame_path))
    assert decoded is not None and decoded.size > 0

    # The dispatcher recorded its attempt, so a missing message is visible later.
    logs = (await db_session.execute(select(AlertLog))).scalars().all()
    assert any(log.handler_type == "db" and log.success for log in logs)

    # And the console reads it back through the API it actually uses.
    response = await test_client.get("/api/v1/violations")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["zone"] == "خط التعبئة"
    assert item["violation_type"] == "NO-Hardhat"
    assert item["frame_url"] == f"/frames/{row.frame_path}"
    assert item["is_resolved"] is False


async def test_the_same_violation_outside_every_zone_does_not_reach_the_dashboard(
    test_client, db_session, monkeypatch, tmp_path
):
    """A bare head outside the work area is not a violation for this site."""
    import app.db.session as database

    monkeypatch.setattr(
        database,
        "AsyncSessionLocal",
        __import__("sqlalchemy.ext.asyncio").ext.asyncio.async_sessionmaker(
            db_session.bind, expire_on_commit=False
        ),
    )
    monkeypatch.setattr(settings, "FRAMES_DIR", str(tmp_path / "evidence"))
    monkeypatch.setattr(settings, "VIOLATION_PERSIST_SECONDS", 0)
    monkeypatch.setattr(settings, "VIOLATION_PERSIST_FLOOR_SECONDS", 0)

    camera = Camera(
        name="كاميرا السور",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.21/live",
        is_active=True,
        zone_mode="silent",
    )
    db_session.add(camera)
    await db_session.commit()

    manager = CameraManager(ZoneViolationDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_args: RepeatingSource())
    started = await manager.start_camera(
        camera.id,
        "rtsp",
        camera.source_uri,
        ["helmet"],
        # The work zone is the far left of the frame; the person is on the right.
        zones=[
            Zone(kind="work", polygon=((0.0, 0.0), (0.2, 0.0), (0.2, 1.0), (0.0, 1.0)), name="ورشة")
        ],
        zone_mode="silent",
    )
    assert started
    await asyncio.sleep(1.0)
    await manager.stop()

    rows = (await db_session.execute(select(Violation))).scalars().all()
    assert rows == []
