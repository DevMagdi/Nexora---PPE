"""One failed alert path must not take a camera down for the rest of the deployment.

`_handle_violations` writes the evidence frame and the violation row. A full disk, a
read-only volume or a locked database raised out of it and ended the processing loop,
so the camera was marked failed and nothing restarted it: the site went blind until
someone restarted the service. The loop now records the failure and keeps watching.
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from app.camera.manager import CameraManager
from app.core.violation_checker import ViolationEvent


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
def manager_with_camera(monkeypatch):
    monkeypatch.setattr("app.camera.manager.save_violation", _fake_save)
    monkeypatch.setattr("app.camera.manager.record_alert_log", _fake_log)
    manager = CameraManager(FakeDetector())
    source = FakeSource()
    monkeypatch.setattr(manager, "_build_source", lambda *_args, **_kwargs: source)
    # every frame produces a violation, so the failing path is hit continuously
    monkeypatch.setattr(
        manager._checker,
        "check",
        lambda *a, **k: [
            ViolationEvent(camera_id=1, violation_type="NO-Hardhat", confidence=0.9, violation_id=1)
        ],
    )
    return manager, source


async def _fake_save(violation):
    return violation.violation_id


async def _fake_log(**kwargs):
    return None


async def test_a_failing_evidence_write_does_not_stop_the_camera(manager_with_camera):
    manager, _source = manager_with_camera
    failures = {"count": 0}

    async def broken_frame_write(self, loop, camera_id, frame):
        failures["count"] += 1
        raise OSError("No space left on device")

    manager._save_violation_frame = broken_frame_write.__get__(manager, CameraManager)

    assert await manager.start_camera(1, "rtsp", "rtsp://192.168.10.20/live") is True
    entry = manager._entries[1]
    await asyncio.sleep(0.4)
    first_seq = entry.frame_seq
    await asyncio.sleep(0.4)

    assert failures["count"] > 0
    assert entry.task is not None and not entry.task.done()
    assert entry.frame_seq > first_seq
    assert manager.is_running(1) is True

    await manager.stop()


async def test_the_alert_queue_survives_a_handler_exception(manager_with_camera):
    manager, _source = manager_with_camera

    class ExplodingDispatcher:
        def __init__(self):
            self.calls = 0

        async def dispatch(self, violation):
            self.calls += 1
            raise RuntimeError("handler blew up")

    dispatcher = ExplodingDispatcher()
    manager._dispatcher = dispatcher
    manager._save_violation_frame = _frame_writer

    await manager._enqueue_alert(
        ViolationEvent(camera_id=1, violation_type="NO-Hardhat", confidence=0.9, violation_id=3)
    )
    await manager._enqueue_alert(
        ViolationEvent(camera_id=1, violation_type="NO-Hardhat", confidence=0.9, violation_id=4)
    )
    await asyncio.wait_for(manager._alert_queue.join(), timeout=2.0)

    assert dispatcher.calls == 2
    assert manager._alert_task is not None and not manager._alert_task.done()

    await manager.stop()


async def _frame_writer(camera_id):
    return f"camera_{camera_id}/violation.jpg"
