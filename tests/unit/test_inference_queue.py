from __future__ import annotations

import asyncio
import threading
import time

import numpy as np

from app.camera.manager import CameraManager
from app.core.inference_queue import InferenceQueue


class RecordingDetector:
    """Records how many inferences overlap and on which thread they ran."""

    def __init__(self, delay: float = 0.005, returns: list | None = None) -> None:
        self.delay = delay
        self.returns = returns
        self.active = 0
        self.max_active = 0
        self.calls = 0
        self.threads: set[str] = set()
        self._guard = threading.Lock()

    def detect(self, frame: int) -> list:
        with self._guard:
            self.active += 1
            self.calls += 1
            self.max_active = max(self.max_active, self.active)
            self.threads.add(threading.current_thread().name)
        try:
            time.sleep(self.delay)
            return self.returns if self.returns is not None else [frame]
        finally:
            with self._guard:
                self.active -= 1


async def test_no_two_inferences_run_concurrently_on_the_shared_model():
    detector = RecordingDetector(delay=0.002)
    queue = InferenceQueue(detector.detect)
    try:

        async def camera(camera_id: int) -> list[int | None]:
            results = []
            for index in range(5):
                results.append(await queue.run(camera_id, index))
                await asyncio.sleep(0)
            return results

        results = await asyncio.gather(*(camera(camera_id) for camera_id in range(8)))

        assert detector.max_active == 1
        assert queue.completed == 40
        assert queue.dropped == 0
        assert all(result is not None for per_camera in results for result in per_camera)
    finally:
        queue.shutdown()


async def test_all_inference_runs_on_the_single_worker_thread():
    detector = RecordingDetector(delay=0.001)
    queue = InferenceQueue(detector.detect)
    try:
        for index in range(10):
            await queue.run(1, index)

        assert len(detector.threads) == 1
        assert next(iter(detector.threads)).startswith("ppe-inference")
    finally:
        queue.shutdown()


async def test_a_busy_camera_does_not_block_another_camera():
    """Camera 1 streams without pause; camera 2's single frame still lands promptly."""
    detector = RecordingDetector(delay=0.05)
    queue = InferenceQueue(detector.detect)
    try:
        stop = asyncio.Event()

        async def busy_camera() -> int:
            frames = 0
            while not stop.is_set():
                await queue.run(1, frames)
                frames += 1
                await asyncio.sleep(0)
            return frames

        busy = asyncio.create_task(busy_camera())
        await asyncio.sleep(0.02)  # let camera 1 take the worker

        started = time.monotonic()
        result = await asyncio.wait_for(queue.run(2, 99), timeout=2.0)
        waited = time.monotonic() - started

        stop.set()
        await busy

        assert result == [99]
        # At most one inference of camera 1 can be ahead of camera 2, never a backlog.
        assert waited < 3 * detector.delay
    finally:
        queue.shutdown()


async def test_frame_is_dropped_while_the_same_camera_still_has_one_in_flight():
    release = threading.Event()

    def blocking_detect(frame: int) -> list[int]:
        release.wait(timeout=5.0)
        return [frame]

    queue = InferenceQueue(blocking_detect)
    try:
        first = asyncio.create_task(queue.run(7, 1))
        while queue.completed == 0 and 7 not in queue._busy:  # wait until it is in flight
            await asyncio.sleep(0.001)

        dropped = await queue.run(7, 2)

        assert dropped is None
        assert queue.dropped == 1

        release.set()
        assert await asyncio.wait_for(first, timeout=2.0) == [1]
        assert queue.completed == 1

        # Once the camera is idle again a new frame is accepted.
        assert await queue.run(7, 3) == [3]
    finally:
        release.set()
        queue.shutdown()


class EndlessSource:
    """Delivers a frame on every read so the processing loop never idles."""

    def __init__(self) -> None:
        self.frames = np.zeros((32, 48, 3), dtype=np.uint8)

    async def connect(self) -> bool:
        return True

    async def read_frame(self) -> np.ndarray:
        await asyncio.sleep(0)
        return self.frames

    async def release(self) -> None:
        return None

    @property
    def is_open(self) -> bool:
        return True


async def test_manager_serves_several_cameras_from_one_inference_thread(monkeypatch):
    """Three cameras must not create three threads competing for the model lock."""
    detector = RecordingDetector(delay=0.005, returns=[])
    manager = CameraManager(detector)  # type: ignore[arg-type]
    monkeypatch.setattr(manager, "_build_source", lambda *_args: EndlessSource())
    try:
        for camera_id in (1, 2, 3):
            assert await manager.start_camera(camera_id, "rtsp", "rtsp://192.168.10.20/live")

        await asyncio.sleep(0.2)

        assert detector.max_active == 1
        assert len(detector.threads) == 1
        assert detector.calls > 3
        for camera_id in (1, 2, 3):
            assert manager._entries[camera_id].frame_seq > 0
            assert manager.is_running(camera_id) is True
    finally:
        await manager.stop()
