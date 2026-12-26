"""A manager that started without its database must pick the cameras up when it answers.

The camera list was read once, in start(), and a read that failed left the manager running
with zero cameras for the life of the process: a box that reboots before the database is ready
comes up watching nothing and reads as an empty plant on the console until somebody restarts
the service. Every other half of the outage story already recovers by itself; this is the one
that did not.
"""

from __future__ import annotations

import asyncio
import os

import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.camera.manager import CameraManager
from app.core.config import settings
from app.db import session as db_session_module
from app.db.models import Camera, CameraZone, Site
from tests.support import log_records


class QuietDetector:
    supported_negative_rules = frozenset()

    def detect(self, frame):
        return []


class SteadySource:
    exhausted = False
    reconnect_allowed = True

    def __init__(self) -> None:
        self.frames = np.zeros((96, 160, 3), dtype=np.uint8)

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
async def camera(db_session):
    site = Site(name="Plant D", kind="factory")
    db_session.add(site)
    await db_session.flush()
    row = Camera(
        id=71,
        name="Kiln line",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.23/live",
        site_id=site.id,
        enabled_classes=["helmet"],
        zone_mode="whole_frame",
        is_active=True,
    )
    db_session.add(row)
    await db_session.commit()
    return row


@pytest.fixture
async def unreachable_then_reachable(monkeypatch):
    """The manager's session factory: dead first, then the real database.

    A real driver against a real address with nothing listening, then a real engine: the same
    sequence a box sees when it boots before PostgreSQL is ready.
    """
    unreachable = create_async_engine(
        "postgresql+asyncpg://sandbox@127.0.0.1:1/nexora", pool_pre_ping=True
    )
    monkeypatch.setattr(
        db_session_module,
        "AsyncSessionLocal",
        async_sessionmaker(unreachable, expire_on_commit=False),
    )
    reachable = create_async_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
    yield async_sessionmaker(reachable, expire_on_commit=False)
    await unreachable.dispose()
    await reachable.dispose()


async def test_the_cameras_arrive_once_the_database_answers(
    monkeypatch, camera, unreachable_then_reachable
):
    monkeypatch.setattr(settings, "CAMERA_RELOAD_INTERVAL_SECONDS", 0.05)
    manager = CameraManager(QuietDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: SteadySource())

    await manager.start()
    try:
        # The database was not there. That is not a plant without cameras, and the health
        # surface says which of the two it is.
        assert manager.health_snapshot()["camera_list"] == "unavailable"
        assert manager.health_snapshot()["workers"] == 0

        # The database answers, and nobody restarts anything.
        monkeypatch.setattr(db_session_module, "AsyncSessionLocal", unreachable_then_reachable)

        deadline = asyncio.get_running_loop().time() + 5.0
        while asyncio.get_running_loop().time() < deadline:
            if manager.health_snapshot()["camera_list"] == "ok":
                break
            await asyncio.sleep(0.02)

        assert manager.health_snapshot()["camera_list"] == "ok"
        assert manager.health_snapshot()["workers"] == 1
        assert camera.id in manager._entries
        assert manager._entries[camera.id].task is not None
    finally:
        await manager.stop()


async def test_a_camera_started_by_hand_while_the_list_was_unread_is_not_started_twice(
    monkeypatch, camera, unreachable_then_reachable
):
    monkeypatch.setattr(settings, "CAMERA_RELOAD_INTERVAL_SECONDS", 0.05)
    manager = CameraManager(QuietDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: SteadySource())

    await manager.start()
    try:
        assert manager.health_snapshot()["camera_list"] == "unavailable"
        # An operator starts this camera by hand while the list is still unread.
        assert await manager._launch_camera(
            camera.id, "rtsp", "rtsp://192.168.10.23/live", zone_mode="whole_frame"
        )
        task_before = manager._entries[camera.id].task

        monkeypatch.setattr(db_session_module, "AsyncSessionLocal", unreachable_then_reachable)
        deadline = asyncio.get_running_loop().time() + 5.0
        while asyncio.get_running_loop().time() < deadline:
            if manager.health_snapshot()["camera_list"] == "ok":
                break
            await asyncio.sleep(0.02)

        assert manager.health_snapshot()["camera_list"] == "ok"
        # One entry, and the same task: the read did not restart what was already running.
        assert list(manager._entries) == [camera.id]
        assert manager._entries[camera.id].task is task_before
    finally:
        await manager.stop()


async def test_readiness_does_not_call_an_unread_camera_list_ready(
    monkeypatch, camera, unreachable_then_reachable
):
    """/ready is the probe a deployment trusts; a list nobody could read is not "ok"."""
    monkeypatch.setattr(settings, "CAMERA_RELOAD_INTERVAL_SECONDS", 60.0)
    manager = CameraManager(QuietDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: SteadySource())
    await manager.start()
    try:
        # The database answers now; only the camera list is still unread, because the reload
        # interval is a minute away. That is the state the probe must not call ready.
        monkeypatch.setattr(db_session_module, "AsyncSessionLocal", unreachable_then_reachable)
        from app.main import create_app

        app = create_app()
        app.state.camera_manager = manager
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/ready")

        assert response.status_code == 503, response.text
        body = response.json()
        assert body["database"] == "ok"
        assert body["camera_list"] == "unavailable"
    finally:
        await manager.stop()


async def test_readiness_does_not_call_a_never_attempted_camera_list_ready(
    monkeypatch, unreachable_then_reachable
):
    """`not_attempted` means nothing was read either, so it is not ready.

    start() is awaited in the lifespan, so a serving process never shows this state. It is
    still the one combination that would answer ready with no camera list behind it, and a
    readiness answer that holds only because the lifespan always calls start() first is one
    refactor away from claiming ready over a manager watching nothing.
    """
    manager = CameraManager(QuietDetector())  # type: ignore[arg-type]
    assert manager.health_snapshot()["camera_list"] == "not_attempted"
    # The probe answers by running a real query through the app's session factory. Point it at
    # this test's own engine, which the fixture disposes, so the connection this request checks
    # out is not left in the shared pool bound to an event loop that is about to close.
    monkeypatch.setattr(db_session_module, "AsyncSessionLocal", unreachable_then_reachable)

    from app.main import create_app

    app = create_app()
    app.state.camera_manager = manager
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/ready")

    assert response.status_code == 503, response.text
    body = response.json()
    assert body["database"] == "ok"
    assert body["cameras"] == "unavailable"
    # The answer keeps the manager's own word for the state instead of flattening both unread
    # states into one: a probe reading this can tell "the read failed" from "no read yet".
    assert body["camera_list"] == "not_attempted"


async def test_a_contradictory_drawing_that_comes_back_with_the_service_warns(
    monkeypatch, camera, db_session
):
    """The restart path loads the same rows, so it must make the same complaint.

    A restricted zone over an ignore zone is the operator's drawing disagreeing with itself.
    The warning used to be logged only when a zone was pushed after an edit, so a camera that
    came back with a contradictory drawing said nothing until somebody edited a zone on it.
    """
    db_session.add_all(
        [
            CameraZone(
                camera_id=camera.id,
                name="منطقة محظورة",
                kind="restricted",
                polygon=[[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
                is_enabled=True,
            ),
            CameraZone(
                camera_id=camera.id,
                name="منطقة تجاهل",
                kind="ignore",
                polygon=[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
                is_enabled=True,
            ),
        ]
    )
    await db_session.commit()

    manager = CameraManager(QuietDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: SteadySource())

    with log_records("app.core.zones") as records:
        await manager.start()
    try:
        assert camera.id in manager._entries
        messages = [record.getMessage() for record in records]
        assert any(
            "restricted zone منطقة محظورة overlaps ignore zone منطقة تجاهل" in message
            for message in messages
        ), messages
    finally:
        await manager.stop()
