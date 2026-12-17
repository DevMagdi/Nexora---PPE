"""Throughput behaviour the numbers in docs/THROUGHPUT.md depend on.

Three things have to be true for that measurement to mean anything, and all three were
false before: the reader keeps reading while the model works, the drop of a newer frame
is counted somewhere an operator can see, and the time logged as "inference" is model
time rather than the wait for a model another camera is holding.
"""

from __future__ import annotations

import asyncio
import time

import numpy as np

from app.camera.manager import CameraManager
from app.core.inference_queue import InferenceQueue


class SlowDetector:
    """A detector that takes a fixed time per frame, like a real one on a small CPU."""

    last_detect_ms = 0.0
    supported_negative_rules = frozenset()

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        started = time.perf_counter()
        time.sleep(self.delay)
        self.last_detect_ms = (time.perf_counter() - started) * 1000
        return []


class FastSource:
    """Delivers frames as fast as it is asked, like a camera that is ahead of the model."""

    exhausted = False
    reconnect_allowed = False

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


async def test_a_slow_model_drops_frames_instead_of_blocking_the_camera(monkeypatch):
    """The drop path must fire from the production call site, not only from a test."""
    detector = SlowDetector(delay=0.05)
    manager = CameraManager(detector)  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: FastSource())
    try:
        assert await manager.start_camera(1, "rtsp", "rtsp://192.168.10.20/live")
        await asyncio.sleep(0.5)

        stats = manager.inference_stats()
        entry = manager._entries[1]
        # The camera kept reading while the model worked, so newer frames were dropped
        # rather than queued behind a 50 ms inference.
        assert stats["dropped"] > 0
        assert stats["completed"] > 0
        # And the frame it did process carries model time, not the wait for the model.
        assert 40 <= entry.last_inference_ms <= 200
        assert entry.last_queue_wait_ms < 100
    finally:
        await manager.stop()


async def test_inference_stats_report_the_shared_queue_and_each_camera(monkeypatch):
    detector = SlowDetector(delay=0.01)
    manager = CameraManager(detector)  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: FastSource())
    try:
        for camera_id in (1, 2):
            assert await manager.start_camera(camera_id, "rtsp", "rtsp://192.168.10.20/live")
        await asyncio.sleep(0.3)

        stats = manager.inference_stats()

        assert set(stats) >= {"completed", "dropped", "in_flight", "max_workers", "cameras"}
        assert stats["max_workers"] == 1  # one model, one worker, by construction
        assert set(stats["cameras"]) == {"1", "2"}
        assert all(
            {"model_ms", "queue_wait_ms", "cycle_ms"} <= set(values)
            for values in stats["cameras"].values()
        )
    finally:
        await manager.stop()


async def test_metrics_exposes_the_queue_counters(test_client):
    """A site reads drops from /metrics instead of guessing why a preview is behind."""
    manager = test_client._transport.app.state.camera_manager
    manager.inference_stats.return_value = {
        "completed": 120,
        "dropped": 7,
        "in_flight": 0,
        "max_workers": 1,
        "cameras": {},
    }

    body = (await test_client.get("/api/v1/metrics")).json()

    assert body["inference"]["completed"] == 120
    assert body["inference"]["dropped"] == 7


async def test_note_dropped_counts_without_touching_the_model():
    queue = InferenceQueue(lambda frame: frame)
    try:
        queue.note_dropped(1)
        queue.note_dropped(1)

        assert queue.stats()["dropped"] == 2
        assert queue.stats()["completed"] == 0
    finally:
        queue.shutdown()


class SilentSource:
    """Delivers two frames, then stops: the case where no next frame ever arrives."""

    exhausted = False
    reconnect_allowed = False

    def __init__(self) -> None:
        self.frames = np.zeros((72, 128, 3), dtype=np.uint8)
        self.reads = 0
        self.stopped = asyncio.Event()

    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        self.reads += 1
        if self.reads > 2:
            await self.stopped.wait()  # the source goes quiet, no error, no frame
        return self.frames

    async def release(self) -> None:
        self.stopped.set()

    @property
    def is_open(self) -> bool:
        return True


class FailingDetector:
    last_detect_ms = 0.0

    def detect(self, frame):
        raise RuntimeError("model exploded")


async def test_a_failed_frame_is_recorded_even_when_the_source_goes_quiet(monkeypatch):
    """No next frame means no reader check; the done-callback still records the failure."""
    manager = CameraManager(FailingDetector())  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: SilentSource())
    try:
        await manager._launch_camera(1, "rtsp", "rtsp://192.168.10.20/live")
        for _ in range(50):
            await asyncio.sleep(0.01)
            if manager.get_connection_status(1) == "error":
                break

        assert manager.get_connection_status(1) == "error"
        assert manager._entries[1].processing_failure is not None
    finally:
        await manager.stop()


async def test_model_time_is_the_call_not_the_wait_for_a_free_worker():
    """Under contention the number must stay the model's, or a busy queue reads as a slow model."""

    def detect(frame):
        time.sleep(0.05)
        return []

    queue = InferenceQueue(detect)
    try:
        first = asyncio.create_task(queue.run_measured(1, 1))
        await asyncio.sleep(0.01)  # camera 1 owns the worker
        second = asyncio.create_task(queue.run_measured(2, 2))
        await asyncio.sleep(0.01)  # camera 2 is queued behind it

        _, first_ms = await first
        _, second_ms = await second

        # Both report the 50 ms call. Timing outside the executor made camera 2 report
        # ~100 ms (its wait plus the call) and the wait collapse to zero.
        assert 40 <= first_ms <= 90
        assert 40 <= second_ms <= 90
    finally:
        queue.shutdown()


async def test_contention_shows_up_as_queue_wait_not_as_model_time(monkeypatch):
    detector = SlowDetector(delay=0.05)
    manager = CameraManager(detector)  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: FastSource())
    try:
        for camera_id in (1, 2, 3, 4):
            assert await manager.start_camera(camera_id, "rtsp", "rtsp://192.168.10.20/live")
        await asyncio.sleep(0.6)

        cameras = manager.inference_stats()["cameras"]
        model_times = [values["model_ms"] for values in cameras.values()]
        waits = [values["queue_wait_ms"] for values in cameras.values()]

        # Every camera reports the model, not the queue: ~50 ms each.
        assert all(40 <= value <= 120 for value in model_times), model_times
        # And the waiting is where the waiting is counted.
        assert max(waits) > 0, waits
    finally:
        await manager.stop()
