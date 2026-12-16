from __future__ import annotations

import asyncio

import numpy as np

from app.camera.manager import CameraManager
from app.core.config import settings


class SlowToReturnSource:
    """Opens normally, drops its stream, then refuses ``failed_connects`` reconnects."""

    def __init__(self, failed_connects: int):
        self.failed_connects = failed_connects
        self.connect_calls = 0
        self.reconnect_calls = 0
        self.reads = 0
        self.releases = 0
        self.serving = False
        self.frames = np.zeros((32, 48, 3), dtype=np.uint8)

    async def connect(self) -> bool:
        self.connect_calls += 1
        await asyncio.sleep(0)
        if self.connect_calls == 1:
            return True  # the camera opens normally at start
        self.reconnect_calls += 1
        if self.reconnect_calls <= self.failed_connects:
            raise RuntimeError("network unreachable")
        self.serving = True
        return True

    async def read_frame(self) -> np.ndarray:
        await asyncio.sleep(0)
        self.reads += 1
        if not self.serving:
            raise RuntimeError("input unavailable")  # the stream is down
        return self.frames

    async def release(self) -> None:
        self.releases += 1

    @property
    def is_open(self) -> bool:
        return True


class FakeDetector:
    def detect(self, frame: np.ndarray) -> list:
        return []


def fast_recovery_settings(monkeypatch) -> None:
    monkeypatch.setattr(settings, "CAMERA_MAX_READ_FAILURES", 1)
    monkeypatch.setattr(settings, "CAMERA_RECONNECT_ATTEMPTS", 1)
    monkeypatch.setattr(settings, "CAMERA_RECONNECT_DELAY_SECONDS", 0.001)
    monkeypatch.setattr(settings, "CAMERA_RECOVERY_BACKOFF_MAX_SECONDS", 0.004)
    monkeypatch.setattr(settings, "FRAME_READ_RETRY_DELAY_SECONDS", 0.001)


async def test_outage_longer_than_the_fast_budget_recovers_without_an_operator(monkeypatch):
    """Five failed reconnects, one allowed fast attempt: the camera must still come back."""
    fast_recovery_settings(monkeypatch)
    source = SlowToReturnSource(failed_connects=5)
    manager = CameraManager(FakeDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_args: source)
    monkeypatch.setattr(settings, "CAMERA_FIRST_FRAME_TIMEOUT_SECONDS", 5.0)

    assert await manager.start_camera(1, "rtsp", "rtsp://192.168.10.20/live") is True
    try:
        entry = manager._entries[1]
        assert entry.frame_seq > 0
        assert manager.get_connection_status(1) == "running"
        assert manager.is_running(1) is True
        # One open at launch, one fast retry, then the background recovery attempts.
        assert source.reconnect_calls > settings.CAMERA_RECONNECT_ATTEMPTS + 2
        # Counters are released once a frame arrives again.
        assert entry.reconnect_attempts == 0
        assert entry.recovery_attempts == 0
    finally:
        await manager.stop_camera(1)


async def test_recovery_keeps_retrying_while_the_source_stays_down(monkeypatch):
    fast_recovery_settings(monkeypatch)
    source = SlowToReturnSource(failed_connects=10_000)
    manager = CameraManager(FakeDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_args: source)

    await manager._launch_camera(1, "rtsp", "rtsp://192.168.10.20/live")
    try:
        deadline = asyncio.get_running_loop().time() + 2.0
        entry = manager._entries[1]
        while asyncio.get_running_loop().time() < deadline and entry.recovery_attempts < 4:
            await asyncio.sleep(0.005)

        assert entry.recovery_attempts >= 4
        assert manager.get_connection_status(1) == "retrying"
        assert manager.is_running(1) is False
        assert entry.task is not None and not entry.task.done()
    finally:
        await manager.stop_camera(1)


async def test_stopping_a_camera_during_recovery_ends_its_task(monkeypatch):
    fast_recovery_settings(monkeypatch)
    source = SlowToReturnSource(failed_connects=10_000)
    manager = CameraManager(FakeDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_args: source)

    await manager._launch_camera(1, "rtsp", "rtsp://192.168.10.20/live")
    entry = manager._entries[1]
    deadline = asyncio.get_running_loop().time() + 2.0
    while asyncio.get_running_loop().time() < deadline and entry.recovery_attempts < 2:
        await asyncio.sleep(0.005)
    assert entry.recovery_attempts >= 2

    await manager.stop_camera(1)

    assert entry.task is not None and entry.task.done()
    assert 1 not in manager._entries
    assert manager.is_running(1) is False
