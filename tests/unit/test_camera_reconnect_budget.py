from __future__ import annotations

import asyncio

import numpy as np
import pytest

from app.camera.manager import CameraManager
from app.core.config import settings


class FlakySource:
    """Fails the reads listed in ``fail_on`` and serves a frame for every other read."""

    def __init__(self, fail_on: set[int]):
        self.fail_on = set(fail_on)
        self.reads = 0
        self.connects = 0
        self.releases = 0
        self.frames = np.zeros((32, 48, 3), dtype=np.uint8)

    async def connect(self) -> bool:
        self.connects += 1
        return True

    async def read_frame(self) -> np.ndarray:
        await asyncio.sleep(0)
        self.reads += 1
        if self.reads in self.fail_on:
            raise RuntimeError("transient network failure")
        return self.frames

    async def release(self) -> None:
        self.releases += 1

    @property
    def is_open(self) -> bool:
        return True


class FakeDetector:
    def detect(self, frame: np.ndarray) -> list:
        return []


def manager_with_source(monkeypatch, source: FlakySource) -> CameraManager:
    manager = CameraManager(FakeDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_args: source)
    monkeypatch.setattr(settings, "CAMERA_MAX_READ_FAILURES", 1)
    monkeypatch.setattr(settings, "CAMERA_RECONNECT_ATTEMPTS", 1)
    monkeypatch.setattr(settings, "CAMERA_RECONNECT_DELAY_SECONDS", 0.001)
    monkeypatch.setattr(settings, "FRAME_READ_RETRY_DELAY_SECONDS", 0.001)
    return manager


async def wait_for_frames(manager: CameraManager, camera_id: int, count: int) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 2.0
    while loop.time() < deadline:
        entry = manager._entries.get(camera_id)
        if entry is not None and entry.frame_seq >= count:
            return
        await asyncio.sleep(0.001)
    entry = manager._entries.get(camera_id)
    produced = entry.frame_seq if entry is not None else 0
    raise AssertionError(f"camera {camera_id} produced {produced} frames, expected {count}")


async def test_camera_recovers_after_more_outages_than_the_reconnect_budget(monkeypatch):
    """Two separate outages, one attempt allowed: the camera must survive both.

    Read 1 fails, then reads 2-5 deliver frames, then read 6 fails. Before the fix the
    attempt counter was only ever incremented, so the second outage found an exhausted
    budget, marked the camera inactive and broke its processing loop for good.
    """
    source = FlakySource(fail_on={1, 6})
    manager = manager_with_source(monkeypatch, source)

    assert await manager.start_camera(1, "rtsp", "rtsp://192.168.10.20/live") is True
    try:
        # Frames 6-9 only exist if the second outage was reconnected instead of fatal.
        await wait_for_frames(manager, 1, 9)

        entry = manager._entries[1]
        assert entry.reconnect_attempts == 0
        assert entry.consecutive_read_failures == 0
        assert manager.get_connection_status(1) == "running"
        assert manager.is_running(1) is True
        # One open at launch plus one reconnect per outage.
        assert source.connects >= 3
    finally:
        await manager.stop_camera(1)


async def test_reconnect_budget_is_still_enforced_within_a_single_outage(monkeypatch):
    """Resetting on recovery must not turn the bounded retry into an endless loop."""
    source = FlakySource(fail_on=set(range(1, 200)))
    manager = manager_with_source(monkeypatch, source)
    monkeypatch.setattr(settings, "CAMERA_FIRST_FRAME_TIMEOUT_SECONDS", 2.0)

    with pytest.raises(ValueError, match="توقّفت المحاولات"):
        await manager.start_camera(2, "rtsp", "rtsp://192.168.10.20/live")

    # One initial open plus exactly one reconnect attempt, never more.
    assert source.connects == 2
    assert source.reads >= 2
