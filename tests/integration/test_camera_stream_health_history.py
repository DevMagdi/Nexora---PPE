"""A stream that drops and comes back must leave a trace in the health history.

Yesterday's failure run cut a camera's stream: the connection status went running ->
retrying with a good message and recovered by itself, but no camera-health event row was
written, so a site reviewing health afterwards saw a camera that had always been fine.
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest
from sqlalchemy import select

from app.camera.http_client import SourceError
from app.camera.manager import CameraManager
from app.core.config import settings
from app.db.models import Camera, CameraHealthEvent, Site
from app.db.session import AsyncSessionLocal


class DroppingSource:
    """Delivers frames, loses the stream for a few reads, then delivers again.

    A DVR that reconnects, or a switch that reboots: the outage is far shorter than the
    watchdog's stale window, which is exactly the case that used to leave no record.
    """

    exhausted = False
    reconnect_allowed = True

    def __init__(self, frames_before_drop: int = 3, dropped_reads: int = 4) -> None:
        self.frames = np.zeros((96, 160, 3), dtype=np.uint8)
        self.served = 0
        self.frames_before_drop = frames_before_drop
        self.dropped_reads = dropped_reads

    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        await asyncio.sleep(0)
        self.served += 1
        if self.frames_before_drop < self.served <= self.frames_before_drop + self.dropped_reads:
            return None
        return self.frames

    async def release(self) -> None:
        return None

    @property
    def is_open(self) -> bool:
        return True


class QuietDetector:
    supported_negative_rules = frozenset()

    def detect(self, frame):
        return []


async def _events(camera_id: int) -> list[CameraHealthEvent]:
    async with AsyncSessionLocal() as session:
        rows = await session.execute(
            select(CameraHealthEvent)
            .where(CameraHealthEvent.camera_id == camera_id)
            .order_by(CameraHealthEvent.id)
        )
        return list(rows.scalars().all())


@pytest.fixture
async def camera(db_session):
    site = Site(name="Plant A", kind="factory")
    db_session.add(site)
    await db_session.flush()
    row = Camera(
        id=41,
        name="Gate 1",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def test_an_interrupted_stream_and_its_recovery_are_both_recorded(monkeypatch, camera):
    monkeypatch.setattr(settings, "CAMERA_MAX_READ_FAILURES", 50)
    monkeypatch.setattr(settings, "FRAME_READ_RETRY_DELAY_SECONDS", 0.001)
    source = DroppingSource()
    manager = CameraManager(QuietDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_args, **_kwargs: source)

    assert await manager._launch_camera(camera.id, "rtsp", "rtsp://192.168.10.20/live")
    try:
        deadline = asyncio.get_running_loop().time() + 3.0
        kinds: list[str] = []
        while asyncio.get_running_loop().time() < deadline:
            kinds = [event.kind for event in await _events(camera.id)]
            if "stream_interrupted" in kinds and "stream_restored" in kinds:
                break
            await asyncio.sleep(0.02)

        assert kinds.count("stream_interrupted") == 1, kinds
        assert kinds.count("stream_restored") == 1, kinds

        recorded = await _events(camera.id)
        interrupted = next(event for event in recorded if event.kind == "stream_interrupted")
        restored = next(event for event in recorded if event.kind == "stream_restored")
        # A stream nobody can see is not a warning: the site is unmonitored while it lasts.
        assert interrupted.severity == "critical"
        assert interrupted.message.strip()
        assert "reason" in (interrupted.details or {})

        assert restored.kind == "stream_restored"
        assert (restored.details or {})["outage_seconds"] >= 0
        # The camera is delivering again, so the recovery is the last word on this outage.
        assert manager.get_connection_status(camera.id) == "running"
    finally:
        await manager.stop_camera(camera.id)


async def test_the_watchdog_does_not_report_the_same_outage_a_second_time(monkeypatch, camera):
    """One outage is one event: the interruption is already in the history."""
    monkeypatch.setattr(settings, "CAMERA_MAX_READ_FAILURES", 50)
    monkeypatch.setattr(settings, "FRAME_READ_RETRY_DELAY_SECONDS", 0.001)
    source = DroppingSource(frames_before_drop=3, dropped_reads=200)
    manager = CameraManager(QuietDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_args, **_kwargs: source)

    assert await manager._launch_camera(camera.id, "rtsp", "rtsp://192.168.10.20/live")
    try:
        entry = manager._entries[camera.id]
        deadline = asyncio.get_running_loop().time() + 3.0
        while asyncio.get_running_loop().time() < deadline and entry.health._lost is False:
            await asyncio.sleep(0.01)
        assert entry.health is not None and entry.health._lost is True

        # The watchdog tick that used to write stream_lost now finds the silence already
        # announced, so the site reads one interruption, not two entries for one outage.
        stale_now = entry.health.frame_at + entry.health.stale_seconds + 60
        assert entry.health.check(stale_now) == []
    finally:
        await manager.stop_camera(camera.id)


class FailingSource:
    """Opens, delivers one frame, then fails every read with the exception it was given."""

    exhausted = False
    reconnect_allowed = False

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.frames = np.zeros((96, 160, 3), dtype=np.uint8)
        self.served = 0

    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        await asyncio.sleep(0)
        self.served += 1
        if self.served == 1:
            return self.frames
        raise self.error

    async def release(self) -> None:
        return None

    @property
    def is_open(self) -> bool:
        return True


async def _interruption_details(monkeypatch, camera, error: Exception) -> dict:
    monkeypatch.setattr(settings, "CAMERA_MAX_READ_FAILURES", 50)
    monkeypatch.setattr(settings, "FRAME_READ_RETRY_DELAY_SECONDS", 0.001)
    manager = CameraManager(QuietDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: FailingSource(error))
    assert await manager._launch_camera(camera.id, "rtsp", "rtsp://192.168.10.20/live")
    try:
        deadline = asyncio.get_running_loop().time() + 3.0
        while asyncio.get_running_loop().time() < deadline:
            for event in await _events(camera.id):
                if event.kind == "stream_interrupted":
                    return event.details or {}
            await asyncio.sleep(0.02)
        raise AssertionError("no interruption was recorded")
    finally:
        await manager.stop_camera(camera.id)


async def test_a_safe_source_message_is_the_reason_it_was_recorded(monkeypatch, camera):
    details = await _interruption_details(
        monkeypatch, camera, SourceError("انقطع الاتصال بجهاز التسجيل")
    )

    assert details["reason"] == "انقطع الاتصال بجهاز التسجيل"


async def test_a_driver_message_never_reaches_the_record(monkeypatch, camera):
    """The reason is the exception type, never its text: a driver string can carry the URI."""
    details = await _interruption_details(
        monkeypatch,
        camera,
        RuntimeError("rtsp://admin:hunter2@192.168.10.9/live read timeout"),
    )

    assert details["reason"] == "RuntimeError"
    assert "hunter2" not in str(details)
    assert "192.168.10.9" not in str(details)
