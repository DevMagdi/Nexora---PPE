"""A finished clip is a finished state, not a blind camera.

An operator uploads a video to see what happened in an incident. That source is asked for one
pass, and when the last frame has been analysed it stops on purpose. The watchdog used to read
that silence as a lost stream and raise a CRITICAL health event, which put a red "camera is not
live" alarm on a camera nobody had asked to watch, in the same panel a supervisor reads for real
outages. Both halves matter here: the finished clip must stay quiet, and a genuinely dead stream
must still shout.
"""

from __future__ import annotations

import asyncio
import time

import numpy as np

from app.camera.health import BLIND, COMPLETED, SEVERITY_CRITICAL, HealthTracker
from app.camera.manager import CameraManager


class QuietDetector:
    def detect(self, frame: np.ndarray) -> list:
        return []


def tracker(stale_seconds: float = 15.0) -> HealthTracker:
    return HealthTracker(
        9, stale_seconds=stale_seconds, min_width=320, min_height=240, drift_warn_seconds=60
    )


class OneShotClip:
    """A file source: it hands over its frames, then says it is exhausted."""

    def __init__(self, frames: int = 2) -> None:
        self.frames = frames
        self.reads = 0
        self.exhausted = False
        self.reconnect_allowed = False
        self.released = False

    async def connect(self) -> bool:
        return True

    async def read_frame(self) -> np.ndarray | None:
        await asyncio.sleep(0)
        if self.reads >= self.frames:
            self.exhausted = True
            return None
        self.reads += 1
        return np.zeros((240, 320, 3), dtype=np.uint8)

    async def release(self) -> None:
        self.released = True

    @property
    def is_open(self) -> bool:
        return not self.released


class DeadStream:
    """A camera that stopped answering without ever finishing: this one is a real fault."""

    def __init__(self) -> None:
        self.reads = 0
        self.exhausted = False
        self.reconnect_allowed = False
        self.released = False

    async def connect(self) -> bool:
        return True

    async def read_frame(self) -> np.ndarray | None:
        await asyncio.sleep(0)
        if self.reads == 0:
            self.reads += 1
            return np.zeros((240, 320, 3), dtype=np.uint8)
        return None

    async def release(self) -> None:
        self.released = True

    @property
    def is_open(self) -> bool:
        return not self.released


def test_a_completed_clip_never_raises_the_critical_silence():
    health = tracker(stale_seconds=15)
    health.note_frame(100.0, 960, 540)

    events = health.note_completed()

    assert [event.kind for event in events] == ["stream_completed"]
    assert all(event.severity != SEVERITY_CRITICAL for event in events)
    # Long after any silence threshold, a finished source stays finished.
    assert health.check(100.0 + 600.0) == []
    assert health.state(100.0 + 600.0) == COMPLETED
    assert health.is_blind(100.0 + 600.0) is False
    assert "انتهى المقطع" in health.reasons(100.0 + 600.0)[0]


def test_a_stream_that_dies_without_finishing_is_still_a_critical_alarm():
    health = tracker(stale_seconds=15)
    health.note_frame(100.0, 960, 540)

    events = health.check(100.0 + 16.0)

    assert [event.kind for event in events] == ["stream_lost"]
    assert events[0].severity == SEVERITY_CRITICAL
    assert health.state(100.0 + 16.0) == BLIND


async def test_the_worker_announces_completion_and_never_a_lost_stream(monkeypatch):
    announced: list[tuple[str, str]] = []

    async def collect(_self, _entry, events) -> None:
        announced.extend((event.kind, event.severity) for event in events)

    monkeypatch.setattr(CameraManager, "_announce_health", collect)

    source = OneShotClip(frames=2)
    manager = CameraManager(QuietDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_args, **_kwargs: source)

    assert await manager.start_camera(9, "file", "file:/tmp/clip.mp4") is True
    await asyncio.sleep(0.2)

    entry = manager._entries[9]
    assert entry.health is not None
    assert entry.health.state(entry.health.frame_at + 600.0) == COMPLETED
    assert entry.health.check(entry.health.frame_at + 600.0) == []
    kinds = [kind for kind, _ in announced]
    assert "stream_completed" in kinds
    assert "stream_lost" not in kinds
    assert all(
        severity != SEVERITY_CRITICAL for kind, severity in announced if kind == "stream_completed"
    )

    await manager.stop_camera(9)


async def test_the_worker_still_reports_a_dead_stream(monkeypatch):
    announced: list[tuple[str, str]] = []

    async def collect(_self, _entry, events) -> None:
        announced.extend((event.kind, event.severity) for event in events)

    monkeypatch.setattr(CameraManager, "_announce_health", collect)

    source = DeadStream()
    manager = CameraManager(QuietDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_args, **_kwargs: source)

    assert await manager.start_camera(7, "rtsp", "rtsp://192.0.2.10/live") is True
    await asyncio.sleep(0.2)

    entry = manager._entries[7]
    assert entry.health is not None
    # A stream that never delivers is reported the moment the reader finds out - critical,
    # because the site is unmonitored - rather than only when the watchdog's window passes.
    assert ("stream_interrupted", SEVERITY_CRITICAL) in announced
    # And one outage is one entry: the watchdog finds the silence already announced.
    entry.health.stale_seconds = 1
    assert entry.health.check(time.monotonic() + 5.0) == []
    kinds = [kind for kind, _ in announced]
    assert kinds.count("stream_interrupted") == 1
    assert "stream_lost" not in kinds

    await manager.stop_camera(7)
