"""The view guard must not have a hole at startup or after a reconnect.

Both cases used to leave a camera unprotected: the reference is stored on the 15th frame,
and the first comparison waited for the next 30-second tick, so on a loaded box a camera
could run for a minute or more with nothing comparing its view to the zones drawn on it.
"""

from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest

from app.camera.health import HealthTracker
from app.camera.manager import CameraManager, _CameraEntry
from app.camera.view_guard import make_thumbnail
from app.core.config import settings


class NoDetector:
    def detect(self, frame: np.ndarray) -> list:
        return []


class ScriptedSource:
    """Frames on demand, so a test can decide when the stream drops and resumes."""

    def __init__(self, frames: list) -> None:
        self.frames = frames
        self.index = 0
        self.released = False

    async def connect(self) -> bool:
        self.released = False
        return True

    async def read_frame(self) -> np.ndarray | None:
        if not self.frames:
            await asyncio.sleep(0.01)
            return None
        frame = self.frames[min(self.index, len(self.frames) - 1)]
        self.index += 1
        await asyncio.sleep(0.001)
        return frame

    async def release(self) -> None:
        self.released = True

    @property
    def is_open(self) -> bool:
        return not self.released


def noise(seed: int, shape: tuple[int, int] = (72, 96)) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 255, (*shape, 3), dtype=np.uint8)


def entry_for() -> _CameraEntry:
    entry = _CameraEntry(camera_id=1, source=None)
    entry.health = HealthTracker(
        1, stale_seconds=15, min_width=320, min_height=240, drift_warn_seconds=60
    )
    return entry


@pytest.fixture(autouse=True)
def no_side_effects(monkeypatch):
    """These tests are about when a check runs, not about the database behind it."""

    async def _ignore_reference(*_args, **_kwargs) -> None:
        return None

    async def _ignore_stale(*_args, **_kwargs) -> None:
        return None

    async def _ignore_announce(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(CameraManager, "_save_view_reference", staticmethod(_ignore_reference))
    monkeypatch.setattr(CameraManager, "_set_zones_stale", staticmethod(_ignore_stale))
    monkeypatch.setattr(CameraManager, "_announce_health", _ignore_announce)


async def _store_reference(manager: CameraManager, entry: _CameraEntry) -> float:
    """Feed the 15 frames that produce the first reference; return the next timestamp."""
    view = noise(0)
    now = 500.0
    for _ in range(15):
        entry.view_thumb = make_thumbnail(view)
        await manager._check_view(entry, view, [], now)
        now += 0.2
    return now


async def test_the_frame_after_the_reference_is_stored_is_judged_immediately():
    manager = CameraManager(NoDetector())
    entry = entry_for()
    now = await _store_reference(manager, entry)

    assert entry.view_ref is not None
    # Due on the next frame, not one interval from now.
    assert entry.view_check_at == 0.0

    await manager._check_view(entry, noise(1), [], now)
    assert entry.view_change_streak == 1


async def test_a_moved_camera_is_flagged_one_interval_after_the_baseline():
    manager = CameraManager(NoDetector())
    entry = entry_for()
    now = await _store_reference(manager, entry)

    await manager._check_view(entry, noise(1), [], now)
    assert entry.view_change_streak == 1
    assert entry.health.view_changed is False

    # One interval later, not two: the first comparison already happened at the baseline.
    await manager._check_view(entry, noise(1), [], now + settings.VIEW_GUARD_INTERVAL_SECONDS + 1)
    assert entry.health.view_changed is True


async def test_the_interval_and_the_threshold_are_unchanged():
    """The fix is where the first check runs, not a shorter window.

    A shorter interval buys false flags from forklifts, lamp banks and sunrise, and every
    false flag stops violations counting on that camera until a person confirms the view.
    """
    assert settings.VIEW_GUARD_INTERVAL_SECONDS == 30.0
    assert settings.VIEW_GUARD_CHANGE_THRESHOLD == 0.40


async def test_a_resumed_stream_is_judged_on_the_frame_that_resumes_it(monkeypatch):
    monkeypatch.setattr(settings, "FRAME_READ_RETRY_DELAY_SECONDS", 0.001)
    monkeypatch.setattr(settings, "CAMERA_RECONNECT_DELAY_SECONDS", 0.001)
    source = ScriptedSource([noise(0)] * 60)
    manager = CameraManager(NoDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_args, **_kwargs: source)

    assert await manager.start_camera(1, "rtsp", "rtsp://192.168.10.20/live") is True
    entry = manager._entries[1]
    for _ in range(250):
        if entry.view_ref is not None:
            break
        await asyncio.sleep(0.02)
    assert entry.view_ref is not None

    # As if a comparison had just run: the interval gate is closed.
    entry.view_check_at = time.monotonic()
    entry.view_change_streak = 0

    # The stream drops and comes back pointing somewhere else.
    source.frames = [None] * 3 + [noise(1)] * 80
    source.index = 0
    for _ in range(400):
        if entry.view_change_streak >= 1:
            break
        await asyncio.sleep(0.02)

    assert entry.view_change_streak >= 1, "the resumed frame was not judged immediately"
    await manager.stop_camera(1)
