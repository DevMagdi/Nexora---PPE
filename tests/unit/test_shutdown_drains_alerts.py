"""Shutdown must not throw away alerts that were already accepted.

Stopping the manager used to cancel the alert worker immediately, so every alert still
sitting in the queue was lost at exactly the moment an operator restarts the service.
Shutdown now refuses new alerts and gives the queued ones a bounded chance to finish.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from app.camera.manager import CameraManager
from app.core.config import settings
from app.core.violation_checker import ViolationEvent

RECORDED: list[dict] = []


class FakeDetector:
    def detect(self, frame):
        return []


class SlowDispatcher:
    """Accepts each alert, takes a moment to send it, records what it sent."""

    def __init__(self, delay: float = 0.15):
        self.delay = delay
        self.sent: list[int] = []

    async def dispatch(self, violation) -> None:
        await asyncio.sleep(self.delay)
        self.sent.append(violation.violation_id)


class StuckDispatcher:
    def __init__(self):
        self.release = asyncio.Event()
        self.sent: list[int] = []

    async def dispatch(self, violation) -> None:
        await self.release.wait()
        self.sent.append(violation.violation_id)


class FakeSource:
    async def release(self) -> None:
        return None


async def _fake_save_violation(violation):
    return violation.violation_id


async def _fake_record_alert_log(**kwargs):
    RECORDED.append(kwargs)


def make_violation(violation_id: int) -> ViolationEvent:
    return ViolationEvent(
        camera_id=1, violation_type="NO-Hardhat", confidence=0.9, violation_id=violation_id
    )


@pytest.fixture
def manager(monkeypatch):
    from app.camera.manager import _CameraEntry

    RECORDED.clear()
    monkeypatch.setattr("app.camera.manager.save_violation", _fake_save_violation)
    monkeypatch.setattr("app.camera.manager.record_alert_log", _fake_record_alert_log)
    monkeypatch.setattr(
        CameraManager,
        "_save_violation_frame",
        lambda self, loop, camera_id, frame: _frame(camera_id),
    )
    m = CameraManager(FakeDetector())
    m._entries[1] = _CameraEntry(camera_id=1, source=FakeSource())
    return m


async def _frame(camera_id):
    return f"camera_{camera_id}/violation.jpg"


async def test_shutdown_sends_the_alerts_already_in_the_queue(manager):
    dispatcher = SlowDispatcher(delay=0.1)
    manager._dispatcher = dispatcher
    for i in range(1, 4):
        await manager._enqueue_alert(make_violation(i))
    assert manager._alert_queue.qsize() == 3

    await manager.stop()

    assert dispatcher.sent == [1, 2, 3]


async def test_shutdown_drops_nothing_after_the_drain_window(manager, monkeypatch):
    monkeypatch.setattr(settings, "ALERT_SHUTDOWN_DRAIN_SECONDS", 0.2)
    dispatcher = StuckDispatcher()
    manager._dispatcher = dispatcher
    await manager._enqueue_alert(make_violation(1))

    started = time.monotonic()
    await manager.stop()
    elapsed = time.monotonic() - started

    assert elapsed < 3.0  # bounded, not waiting forever on a wedged mail server
    assert manager._alert_task is None
    assert dispatcher.sent == []


async def test_no_new_alert_is_accepted_once_shutdown_began(manager):
    manager._dispatcher = SlowDispatcher(delay=0.0)
    manager._accepting_alerts = False

    await manager._enqueue_alert(make_violation(9))

    assert manager._alert_queue.qsize() == 0
