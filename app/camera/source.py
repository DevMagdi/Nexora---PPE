from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np


class CameraSource(ABC):
    # A live camera is a freshness problem: the newest frame matters and an old one is worthless,
    # so the manager drops a frame that arrives while the model is busy. A file is evidence: every
    # frame of a recorded clip matters, so the manager waits for the model instead of dropping.
    complete_analysis: bool = False

    @abstractmethod
    async def connect(self) -> bool: ...

    @abstractmethod
    async def read_frame(self) -> np.ndarray | None: ...

    @abstractmethod
    async def release(self) -> None: ...

    @property
    @abstractmethod
    def is_open(self) -> bool: ...
