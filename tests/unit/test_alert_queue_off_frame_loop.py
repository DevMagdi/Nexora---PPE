"""Alert delivery must never hold up frame processing.

The SMTP send used to be awaited inside the frame loop, so a mail server that stalled
stopped frames for every viewer on that camera. Alerts now go through a bounded queue
drained by a background worker: the loop returns immediately, and a full queue drops
and records the alert instead of growing without limit.
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from app.camera.manager import CameraManager
from app.core.config import settings
from app.core.violation_checker import ViolationEvent


class FakeDetector:
    def detect(self, frame):
        return []


class StalledDispatcher:
    """Stands in for an SMTP server that accepts the connection and never answers."""

    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.dispatched: list[int] = []

    async def dispatch(self, violation) -> None:
        self.started.set()
        await self.release.wait()
        self.dispatched.append(violation.violation_id)


class RecordingDispatcher:
    def __init__(self):
        self.dispatched: list[int] = []
        self.release = asyncio.Event()

    async def dispatch(self, violation) -> None:
        self.dispatched.append(violation.violation_id)


def make_violation(violation_id: int) -> ViolationEvent:
    return ViolationEvent(
        camera_id=1,
        violation_type="NO-Hardhat",
        confidence=0.9,
        violation_id=violation_id,
    )


@pytest.fixture
def manager(monkeypatch):
    created = []

    def build():
        m = CameraManager(FakeDetector())
        created.append(m)
        return m

    monkeypatch.setattr("app.camera.manager.save_violation", _fake_save_violation)
    monkeypatch.setattr("app.camera.manager.record_alert_log", _fake_record_alert_log)
    RECORDED.clear()
    monkeypatch.setattr(
        CameraManager,
        "_save_violation_frame",
        lambda self, loop, camera_id, frame: _fake_frame(camera_id),
    )
    return build, created


async def _fake_save_violation(violation):
    return violation.violation_id


async def _fake_record_alert_log(**kwargs):
    RECORDED.append(kwargs)


async def _fake_frame(camera_id):
    return f"camera_{camera_id}/violation.jpg"


RECORDED: list[dict] = []


def entry_for(manager_obj):
    return manager_obj._entries.setdefault(1, _entry())


class FakeSource:
    def __init__(self):
        self.released = False

    async def release(self) -> None:
        self.released = True


def _entry():
    from app.camera.manager import _CameraEntry

    return _CameraEntry(camera_id=1, source=FakeSource())


async def test_a_stalled_smtp_server_does_not_block_the_frame_loop(manager):
    build, created = manager
    m = build()
    dispatcher = StalledDispatcher()
    m._dispatcher = dispatcher
    frame = np.zeros((32, 48, 3), dtype=np.uint8)

    # The old code awaited the send here and this call never returned.
    await asyncio.wait_for(
        m._handle_violations(entry_for(m), [make_violation(7)], frame), timeout=1.0
    )

    await asyncio.wait_for(dispatcher.started.wait(), timeout=1.0)
    assert dispatcher.dispatched == []

    dispatcher.release.set()
    await asyncio.wait_for(m._alert_queue.join(), timeout=1.0)
    assert dispatcher.dispatched == [7]
    await m.stop()


async def test_alerts_keep_the_same_content_and_order(manager):
    build, created = manager
    m = build()
    dispatcher = RecordingDispatcher()
    m._dispatcher = dispatcher
    frame = np.zeros((32, 48, 3), dtype=np.uint8)
    violations = [make_violation(1), make_violation(2), make_violation(3)]

    await m._handle_violations(entry_for(m), violations, frame)
    await asyncio.wait_for(m._alert_queue.join(), timeout=1.0)

    assert dispatcher.dispatched == [1, 2, 3]
    assert all(v.frame_path for v in violations)
    assert [r["handler_type"] for r in RECORDED] == ["db", "db", "db"]
    await m.stop()


async def test_the_queue_is_bounded_and_drops_are_recorded(manager, monkeypatch):
    build, created = manager
    m = build()
    m._dispatcher = StalledDispatcher()
    m._alert_queue = asyncio.Queue(maxsize=2)
    frame = np.zeros((32, 48, 3), dtype=np.uint8)
    RECORDED.clear()

    await m._handle_violations(entry_for(m), [make_violation(i) for i in range(1, 6)], frame)

    assert m._alert_queue.qsize() == 2
    assert m._alert_queue.maxsize == 2
    dropped = [r for r in RECORDED if r["handler_type"] == "queue"]
    assert len(dropped) == 3
    assert all(r["success"] is False for r in dropped)
    # A code, not a sentence: the screen translates it and the sentence would be English on an
    # Arabic panel.
    assert all(r["error_msg"] == "alert_queue_full" for r in dropped)
    await m.stop()


async def test_stop_cancels_the_alert_worker(manager):
    build, created = manager
    m = build()
    m._dispatcher = StalledDispatcher()
    frame = np.zeros((32, 48, 3), dtype=np.uint8)

    await m._handle_violations(entry_for(m), [make_violation(9)], frame)
    worker = m._alert_task
    assert worker is not None and not worker.done()

    await m.stop()

    assert m._alert_task is None
    assert worker.cancelled() or worker.done()


async def test_queue_depth_is_configurable_and_positive():
    with pytest.raises(ValueError):
        settings.__class__(_env_file=None, ALERT_QUEUE_MAX=0)
