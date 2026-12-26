"""A camera cannot hand the worker a frame nobody can hold.

Uploads are capped at 24 MP, but a camera streaming 8000x8000 was accepted: the source decodes
the frame, and the worker then retains 192 MB of uint8 for it and copies it into two inference
slots, about 400 MB. The ceiling cannot stop the decode - the shape only exists once the frame
is decoded - so what it stops is the retention, the copy and the frame being treated as
evidence. It is refused with a health event and an honest message instead of a silent drop,
and a normal frame is untouched.
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest
from sqlalchemy import select

from app.camera.manager import CameraManager
from app.core.config import settings
from app.db.models import Camera, CameraHealthEvent, Site
from app.db.session import AsyncSessionLocal

# 8000x8000 is 64 MP and 192 MB if it were ever materialised. A broadcast view has the same
# shape and costs nothing, which is exactly the frame this guard exists to refuse.
HUGE = np.broadcast_to(np.zeros((1, 1, 3), dtype=np.uint8), (8000, 8000, 3))
NORMAL = np.zeros((480, 640, 3), dtype=np.uint8)


class CountingDetector:
    """Counts what reached the model, so "refused" means refused before inference."""

    last_detect_ms = 0.0
    supported_negative_rules = frozenset()

    def __init__(self) -> None:
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        return []


class FixedSource:
    exhausted = False
    reconnect_allowed = True

    def __init__(self, frame) -> None:
        self.frame = frame

    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        await asyncio.sleep(0.001)
        return self.frame

    async def release(self) -> None:
        return None

    @property
    def is_open(self) -> bool:
        return True


async def _events(camera_id: int) -> list[CameraHealthEvent]:
    async with AsyncSessionLocal() as session:
        rows = await session.execute(
            select(CameraHealthEvent).where(CameraHealthEvent.camera_id == camera_id)
        )
        return list(rows.scalars().all())


@pytest.fixture
async def camera(db_session):
    site = Site(name="Plant B", kind="factory")
    db_session.add(site)
    await db_session.flush()
    row = Camera(
        id=52,
        name="Line 2",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.21/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def test_an_oversized_frame_is_refused_and_reported(monkeypatch, camera):
    detector = CountingDetector()
    manager = CameraManager(detector)  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: FixedSource(HUGE))
    monkeypatch.setattr(settings, "FRAME_READ_RETRY_DELAY_SECONDS", 0.01)

    assert await manager._launch_camera(camera.id, "rtsp", "rtsp://192.168.10.21/live")
    try:
        deadline = asyncio.get_running_loop().time() + 3.0
        rows: list[CameraHealthEvent] = []
        while asyncio.get_running_loop().time() < deadline:
            rows = await _events(camera.id)
            if any(row.kind == "frame_too_large" for row in rows):
                break
            await asyncio.sleep(0.02)

        refused = [row for row in rows if row.kind == "frame_too_large"]
        # One flood is one event, not one per refused frame.
        assert len(refused) == 1, [row.kind for row in rows]
        details = refused[0].details or {}
        assert details["width"] == 8000 and details["height"] == 8000
        assert details["pixels"] == 64_000_000
        assert details["max_pixels"] == settings.STREAM_MAX_PIXELS
        # The consequence is the same as a blind camera: nothing is counted on this camera
        # while every frame is refused, so the event is critical, not a warning.
        assert refused[0].severity == "critical"
        assert refused[0].message.strip()

        # Nothing was analysed, and the camera is not called blind: the stream is delivering.
        assert detector.calls == 0
        health = manager.camera_health(camera.id)
        assert health is not None
        assert health["state"] == "degraded"
        assert any("ميجابكسل" in reason for reason in health["reasons"])
    finally:
        await manager.stop_camera(camera.id)


async def test_a_normal_frame_is_untouched(monkeypatch, camera):
    detector = CountingDetector()
    manager = CameraManager(detector)  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: FixedSource(NORMAL))

    assert await manager._launch_camera(camera.id, "rtsp", "rtsp://192.168.10.21/live")
    try:
        deadline = asyncio.get_running_loop().time() + 3.0
        entry = manager._entries[camera.id]
        while asyncio.get_running_loop().time() < deadline and detector.calls == 0:
            await asyncio.sleep(0.01)

        assert detector.calls > 0
        assert entry.frame_seq > 0
        assert [row.kind for row in await _events(camera.id) if row.kind == "frame_too_large"] == []
    finally:
        await manager.stop_camera(camera.id)
