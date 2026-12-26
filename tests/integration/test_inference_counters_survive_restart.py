"""The shared model's counters must survive the process that counted them.

Yesterday's failure run killed the worker: `completed` and `dropped` came back as zero, so
the frames the outage cost were invisible afterwards. The counters are now written to the
database as they move, and a new process continues them.
"""

from __future__ import annotations

import asyncio
import contextlib
import os

import numpy as np
import pytest
from sqlalchemy import select

from app.camera.manager import CameraManager
from app.core.config import settings
from app.db.models import InferenceCounter
from app.db.repository import INFERENCE_COUNTER_ROW_ID
from app.db.session import AsyncSessionLocal


class SlowDetector:
    """A model that takes real time per frame, so frames are dropped while it works."""

    last_detect_ms = 0.0
    supported_negative_rules = frozenset()

    def __init__(self, delay: float = 0.02) -> None:
        self.delay = delay

    def detect(self, frame):
        import time as _time

        _time.sleep(self.delay)
        return []


class FastSource:
    exhausted = False
    reconnect_allowed = True

    def __init__(self) -> None:
        self.frames = np.zeros((72, 128, 3), dtype=np.uint8)

    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        await asyncio.sleep(0.001)
        return self.frames

    async def release(self) -> None:
        return None

    @property
    def is_open(self) -> bool:
        return True


@pytest.fixture(autouse=True)
async def _fresh_module_engine():
    """Give each test a module-level engine with no inherited connections.

    ``app.db.session.engine`` is created at import and lives for the whole session, so its
    pool can still hold connections bound to a previous test's event loop - which shows up as
    a RuntimeError from the manager's own database reads, in the middle of a full suite and
    never in a single-file run. Disposing it before and after makes each test open its own.
    """
    from app.db.session import engine as module_engine

    await module_engine.dispose()
    yield
    await module_engine.dispose()


async def _stored() -> tuple[int, int]:
    """Read the row through an engine of this test's own.

    The module-level engine is created at import and can still hold connections bound to a
    previous test's event loop; reading through it made these assertions depend on the
    harness rather than on what was written.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            row = await session.get(InferenceCounter, INFERENCE_COUNTER_ROW_ID)
            if row is None:
                return 0, 0
            return int(row.completed), int(row.dropped)
    finally:
        await engine.dispose()


async def _running_manager(monkeypatch, seconds: float = 0.4) -> CameraManager:
    manager = CameraManager(SlowDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_args, **_kwargs: FastSource())
    await manager.start()
    await manager.start_camera(9, "rtsp", "rtsp://192.168.10.20/live")
    await asyncio.sleep(seconds)
    return manager


async def _kill(manager: CameraManager) -> None:
    """Stop the tasks the way a killed process does: no shutdown path, no last write."""
    tasks = [manager._counts_task, manager._health_task, manager._cleanup_task]
    tasks += [entry.task for entry in manager._entries.values() if entry.task is not None]
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
    manager._entries.clear()
    manager._inference.shutdown()


async def test_a_clean_restart_continues_the_counters(monkeypatch, db_session):
    first = await _running_manager(monkeypatch)
    try:
        # The camera stops before the numbers are read, so the clean stop writes exactly the
        # totals this test compares: a frame counted between the read and the write would
        # make the assertion a race rather than a check.
        await first.stop_camera(9)
        await asyncio.sleep(0.05)
        before = first.inference_stats()
        assert before["completed"] > 0 and before["dropped"] > 0
        assert before["counted_since"] is not None
    finally:
        await first.stop()

    stored = await _stored()
    assert stored == (before["completed"], before["dropped"])

    second = CameraManager(SlowDetector())  # type: ignore[arg-type]
    await second.start()
    try:
        after = second.inference_stats()
        # Not zero: the numbers a site reads after a restart are the installation's, not a
        # fresh process's. (Nothing has been processed yet, so they are exactly the stored ones.)
        assert after["completed"] == before["completed"]
        assert after["dropped"] == before["dropped"]
    finally:
        await second.stop()


async def test_a_killed_worker_loses_at_most_one_flush_window(monkeypatch, db_session):
    monkeypatch.setattr(settings, "INFERENCE_COUNTER_FLUSH_SECONDS", 0.05)
    first = await _running_manager(monkeypatch, seconds=0.3)
    # Measure how fast this machine counts, so the loss window is a number from this run
    # rather than a guess that a much longer outage would also pass.
    earlier = first.inference_stats()
    await asyncio.sleep(0.05)
    later = first.inference_stats()
    before = first.inference_stats()
    await _kill(first)

    stored = await _stored()
    assert stored[0] > 0 and stored[1] > 0
    # A hard kill costs at most what was counted since the last write - one flush window at
    # this run's own rate - and never the history.
    completed_per_window = later["completed"] - earlier["completed"]
    dropped_per_window = later["dropped"] - earlier["dropped"]
    assert before["completed"] - stored[0] <= completed_per_window + 2
    assert before["dropped"] - stored[1] <= dropped_per_window + 5

    second = CameraManager(SlowDetector())  # type: ignore[arg-type]
    await second.start()
    try:
        assert second.inference_stats()["completed"] >= stored[0]
    finally:
        await second.stop()


async def test_a_start_that_cannot_read_the_counters_never_writes_over_them(
    monkeypatch, db_session
):
    """The outage scenario: the API starts while the database is still coming up.

    A load that fails looks exactly like an empty table - zeros - and the flush five seconds
    later would write that zero over the stored total, with the old counted_since date making
    it look real. Nothing may be written until the stored totals have actually been read.
    """
    from datetime import UTC, datetime

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db import session as db_session_module
    from app.db.models import InferenceCounter

    moment = datetime.now(UTC).replace(tzinfo=None)
    db_session.add(
        InferenceCounter(
            id=INFERENCE_COUNTER_ROW_ID,
            completed=480,
            dropped=96,
            counted_since=moment,
            updated_at=moment,
        )
    )
    await db_session.commit()

    unreachable = create_async_engine(
        "postgresql+asyncpg://sandbox@127.0.0.1:1/nexora", pool_pre_ping=True
    )
    real_factory = db_session_module.AsyncSessionLocal
    monkeypatch.setattr(
        db_session_module,
        "AsyncSessionLocal",
        async_sessionmaker(unreachable, expire_on_commit=False),
    )
    manager = CameraManager(SlowDetector())  # type: ignore[arg-type]
    try:
        await manager.start()
        assert manager._counters_loaded is False
        # The flush runs anyway, and must leave the row alone rather than write this
        # process's zero over it.
        await manager._save_inference_counters()
    finally:
        await manager.stop()
        monkeypatch.setattr(db_session_module, "AsyncSessionLocal", real_factory)
        await unreachable.dispose()

    db_session.expire_all()
    row = await db_session.get(InferenceCounter, INFERENCE_COUNTER_ROW_ID)
    assert row is not None
    assert (row.completed, row.dropped) == (480, 96)
    assert row.counted_since is not None


async def test_a_late_load_adds_this_process_count_instead_of_replacing_it(monkeypatch, db_session):
    """The database comes up after the API: both halves of the count are real.

    The stored totals are what the last process counted; the frames this one processed while
    the database was away are just as real, so the late load adds them rather than choosing
    one number over the other. And a second load must not add the stored totals again.
    """
    from datetime import UTC, datetime

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db import session as db_session_module
    from app.db.models import InferenceCounter

    moment = datetime.now(UTC).replace(tzinfo=None)
    db_session.add(
        InferenceCounter(
            id=INFERENCE_COUNTER_ROW_ID,
            completed=480,
            dropped=96,
            counted_since=moment,
            updated_at=moment,
        )
    )
    await db_session.commit()

    unreachable = create_async_engine(
        "postgresql+asyncpg://sandbox@127.0.0.1:1/nexora", pool_pre_ping=True
    )
    real_factory = db_session_module.AsyncSessionLocal
    monkeypatch.setattr(
        db_session_module,
        "AsyncSessionLocal",
        async_sessionmaker(unreachable, expire_on_commit=False),
    )
    manager = CameraManager(SlowDetector())  # type: ignore[arg-type]
    try:
        await manager.start()
        assert manager._counters_loaded is False
        # Frames this process processed while the database was away.
        manager._inference.seed(10, 5)
        # The database is back: a fresh engine, because the module's pool can still hold
        # connections from a previous test's event loop.
        reachable = create_async_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
        monkeypatch.setattr(
            db_session_module,
            "AsyncSessionLocal",
            async_sessionmaker(reachable, expire_on_commit=False),
        )

        await manager._save_inference_counters()
        assert manager.inference_stats()["completed"] == 490
        assert manager.inference_stats()["dropped"] == 101

        # A second restore must not add the stored totals a second time.
        assert await manager._restore_inference_counters() is True
        assert manager.inference_stats()["completed"] == 490
        assert manager.inference_stats()["dropped"] == 101
    finally:
        await manager.stop()
        monkeypatch.setattr(db_session_module, "AsyncSessionLocal", real_factory)
        await unreachable.dispose()
        await reachable.dispose()

    assert await _stored() == (490, 101)


async def test_the_first_run_starts_from_zero_and_records_when_counting_began(
    monkeypatch, db_session
):
    manager = CameraManager(SlowDetector())  # type: ignore[arg-type]
    await manager.start()
    try:
        async with AsyncSessionLocal() as session:
            rows = (await session.execute(select(InferenceCounter))).scalars().all()
        assert rows == []
        assert manager.inference_stats()["completed"] == 0
    finally:
        await manager.stop()

    async with AsyncSessionLocal() as session:
        row = await session.get(InferenceCounter, INFERENCE_COUNTER_ROW_ID)
    assert row is not None and row.counted_since is not None
