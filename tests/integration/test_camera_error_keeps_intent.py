"""A transient error must not switch a camera off for good.

When the processing loop ended on an error, the camera row was set to `is_active=False`.
Startup only restores cameras that are still active, so after the next restart that
camera never came back: a momentary fault turned into a permanently off camera, with
the operator's intent quietly discarded. An error is a technical state; the operator's
decision to run the camera is not ours to clear.
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.camera.manager import CameraManager
from app.db.models import Base, Camera


class FakeSource:
    def __init__(self):
        self.released = False

    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        await asyncio.sleep(0.005)
        return np.zeros((32, 48, 3), dtype=np.uint8)

    async def release(self) -> None:
        self.released = True

    @property
    def is_open(self) -> bool:
        return not self.released


class FakeDetector:
    def detect(self, frame):
        return []


@pytest.fixture
async def camera_store(tmp_path, monkeypatch):
    """A real database the manager can write to, isolated from the global engine."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'cameras.db'}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", factory)

    async with factory() as session:
        camera = Camera(
            name="Error Cam",
            source_type="rtsp",
            source_uri="rtsp://192.168.10.20/live",
            enabled_classes=["helmet"],
            is_active=True,
        )
        session.add(camera)
        await session.commit()
        await session.refresh(camera)
        camera_id = camera.id

    yield camera_id, factory
    await engine.dispose()


async def _stored(factory, camera_id):
    async with factory() as session:
        return await session.get(Camera, camera_id)


async def test_an_error_keeps_the_camera_active_for_the_next_start(camera_store, monkeypatch):
    import app.camera.manager as manager_module

    camera_id, factory = camera_store
    monkeypatch.setattr(
        manager_module,
        "resolve_ppe_conflicts",
        lambda detections: (_ for _ in ()).throw(RuntimeError("inference exploded")),
    )
    manager = CameraManager(FakeDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: FakeSource())

    await manager._launch_camera(camera_id, "rtsp", "rtsp://192.168.10.20/live")
    entry = manager._entries[camera_id]
    await asyncio.wait_for(entry.task, timeout=5)

    stored = await _stored(factory, camera_id)
    assert stored.is_active is True  # the operator still wants this camera
    assert stored.last_error  # the failure is recorded for the next person
    assert manager.get_connection_status(camera_id) == "error"


async def test_a_finished_file_source_still_marks_the_camera_inactive(camera_store, monkeypatch):
    """A completed video is genuinely finished, so that path keeps clearing the flag."""

    class ExhaustedSource(FakeSource):
        exhausted = True

        async def read_frame(self):
            return None

    camera_id, factory = camera_store
    manager = CameraManager(FakeDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: ExhaustedSource())

    await manager._launch_camera(camera_id, "file", "site.mp4")
    entry = manager._entries[camera_id]
    await asyncio.wait_for(entry.task, timeout=5)

    stored = await _stored(factory, camera_id)
    assert stored.is_active is False
