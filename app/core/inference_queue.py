"""Single-consumer inference queue for the one shared PPE model.

The detector wraps a single model object, and that object cannot be called from two
threads at the same time: `PPEDetector.detect` serialises calls with its own lock.
Serialising is correct, but handing every frame of every camera to the default executor
created N runnable tasks and N threads all waiting on that one lock, so throughput
collapsed with camera count and a busy camera starved the others.

This queue keeps exactly one worker thread for the model, so no two inferences can run
concurrently even if the detector's lock were removed.

A camera keeps at most one frame in flight: `CameraManager` reads the next frame while
the model works on the previous one and drops the newer frame when the camera is still
busy, which is what keeps a preview current instead of letting the decoder buffer grow
behind a slow model. That drop is recorded here (`note_dropped`) so the number is
visible in `/api/v1/metrics` rather than being an adjective.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Hashable
from concurrent.futures import ThreadPoolExecutor
from typing import Any


class InferenceQueue:
    """Runs inference for many cameras on one shared model through one worker."""

    def __init__(self, detect: Callable[[Any], Any], *, max_workers: int = 1) -> None:
        self._detect = detect
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="ppe-inference"
        )
        self._max_workers = max_workers
        self._busy: set[Hashable] = set()
        self._guard = threading.Lock()
        self.completed = 0
        self.dropped = 0

    def seed(self, completed: int, dropped: int) -> None:
        """Continue from the numbers a previous process wrote down.

        Called once, before the first frame, with what the database kept: a restart then
        reports the installation's totals instead of a fresh zero that hides what the
        outage cost.
        """
        with self._guard:
            self.completed = max(0, int(completed))
            self.dropped = max(0, int(dropped))

    def is_busy(self, camera_id: Hashable) -> bool:
        """True while this camera still has a frame at the model."""
        with self._guard:
            return camera_id in self._busy

    def note_dropped(self, camera_id: Hashable) -> None:
        """Record a frame the caller discarded because this camera was still busy."""
        with self._guard:
            self._count_drop_locked()

    def _count_drop_locked(self) -> None:
        """The one place the counter moves; callers hold the lock or are inside it."""
        self.dropped += 1

    def stats(self) -> dict[str, int]:
        """Counters a site can watch: completed inferences and dropped frames.

        ``completed`` counts every detection this process ran: camera frames that came through
        this queue, and images submitted to ``POST /inference/image``, which are detected on
        the request path and counted through ``note_external_inference``. ``dropped`` and
        ``in_flight`` are the queue's own - they describe camera frames competing for the model.
        """
        with self._guard:
            return {
                "completed": self.completed,
                "dropped": self.dropped,
                "in_flight": len(self._busy),
                "max_workers": self._max_workers,
            }

    def note_external_inference(self) -> None:
        """Count a detection that ran outside this queue.

        An uploaded image is one request, one frame, on its own thread; it never competes for
        the model through the queue, so without this the ``completed`` counter would mean less
        than its name says and a console reading it would undercount what the process did.
        """
        with self._guard:
            self.completed += 1

    async def run(self, camera_id: Hashable, frame: Any) -> Any | None:
        """Run one inference for ``camera_id``.

        Returns the detector output, or ``None`` when this camera still has a frame
        in flight and the new frame was dropped.
        """
        result, _ = await self.run_measured(camera_id, frame)
        return result

    def _timed(self, frame: Any) -> tuple[Any, float]:
        """Run the model and return its output with the time spent inside the call.

        Stamped inside the worker thread, not around the await: timing outside the
        executor also counted the time a frame sat in the executor queue behind another
        camera, so a busy queue reported itself as a slow model and the wait collapsed to
        zero. Measured here, the number is the call.
        """
        started = time.perf_counter()
        result = self._detect(frame)
        return result, (time.perf_counter() - started) * 1000

    async def run_measured(self, camera_id: Hashable, frame: Any) -> tuple[Any | None, float]:
        """Run one inference and return its output with the model time for that call.

        The duration travels with the result instead of being read back from the detector
        afterwards: by then the worker may already be running another camera's frame, and
        the caller would attribute that frame's time to this one.
        """
        with self._guard:
            if camera_id in self._busy:
                self._count_drop_locked()
                return None, 0.0
            self._busy.add(camera_id)
        try:
            result, run_ms = await asyncio.get_running_loop().run_in_executor(
                self._executor, self._timed, frame
            )
        finally:
            with self._guard:
                self._busy.discard(camera_id)
        with self._guard:
            self.completed += 1
        return result, run_ms

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False)
