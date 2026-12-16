"""Single-consumer inference queue for the one shared PPE model.

The detector wraps a single Ultralytics model instance, and that object cannot be
called from two threads at the same time: `PPEDetector.detect` serialises calls with
its own lock. Serialising is correct, but the previous call path handed every frame
of every camera straight to the default executor, so a site with N cameras created N
runnable tasks and N threads all waiting on that one lock. Throughput collapsed with
camera count, memory grew with the backlog, and a busy camera could keep the model
occupied while the others starved.

This queue keeps exactly one worker thread for the model, so no two inferences can
ever run concurrently even if the detector's lock were removed. It also gives every
camera at most one frame in flight: a frame that arrives while that camera already
has one in flight is dropped instead of queued, which bounds the backlog by the
number of cameras and keeps one slow camera from piling frames up in memory.
"""

from __future__ import annotations

import asyncio
import threading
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
        self._busy: set[Hashable] = set()
        self._guard = threading.Lock()
        self.completed = 0
        self.dropped = 0

    async def run(self, camera_id: Hashable, frame: Any) -> Any | None:
        """Run one inference for ``camera_id``.

        Returns the detector output, or ``None`` when this camera still has a frame
        in flight and the new frame was dropped.
        """
        with self._guard:
            if camera_id in self._busy:
                self.dropped += 1
                return None
            self._busy.add(camera_id)
        try:
            result = await asyncio.get_running_loop().run_in_executor(
                self._executor, self._detect, frame
            )
        finally:
            with self._guard:
                self._busy.discard(camera_id)
        with self._guard:
            self.completed += 1
        return result

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False)
