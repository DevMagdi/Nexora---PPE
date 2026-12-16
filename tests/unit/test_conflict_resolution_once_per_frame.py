"""Conflict resolution must happen once per frame, not once per consumer.

`resolve_ppe_conflicts` ran in the detector, again in the manager, again in the checker
and again for each annotated image, so every frame paid for the same spatial work four or
five times on every camera. It is deterministic and idempotent, so the result is computed
once and reused.
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

import app.camera.manager as manager_module
import app.core.frame_annotator as annotator_module
import app.core.violation_checker as checker_module
from app.camera.manager import CameraManager
from app.core.detector import Detection


class CountingDetector:
    """Returns one person with a helmet and one stray helmet, no real model needed."""

    def __init__(self):
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        return [
            Detection(0, "Person", 0.9, 10, 10, 110, 210),
            Detection(1, "Hardhat", 0.8, 20, 20, 60, 50),
        ]


class FrameSource:
    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        await asyncio.sleep(0.005)
        return np.zeros((240, 320, 3), dtype=np.uint8)

    async def release(self) -> None:
        return None


@pytest.fixture
def resolve_calls(monkeypatch):
    counter = {"n": 0}
    original = annotator_module.resolve_ppe_conflicts

    def counting(detections, *args, **kwargs):
        counter["n"] += 1
        return original(detections, *args, **kwargs)

    for module in (manager_module, annotator_module, checker_module):
        if hasattr(module, "resolve_ppe_conflicts"):
            monkeypatch.setattr(module, "resolve_ppe_conflicts", counting)
    return counter


async def test_one_frame_resolves_conflicts_at_most_twice(monkeypatch, resolve_calls):
    manager = CameraManager(CountingDetector())
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: FrameSource())
    monkeypatch.setattr(manager, "_handle_violations", _no_violations)

    assert await manager.start_camera(1, "rtsp", "rtsp://192.168.10.20/live") is True
    entry = manager._entries[1]
    before = resolve_calls["n"]
    frames_before = entry.frame_seq
    await asyncio.sleep(0.4)
    frames = entry.frame_seq - frames_before
    calls = resolve_calls["n"] - before

    await manager.stop()

    assert frames >= 5
    # Before the fix this was 4-5 per frame (detector, manager, checker, two annotations).
    assert calls <= 2 * frames + 2, f"{calls} resolutions for {frames} frames"


async def _no_violations(self, entry, violations, frame):
    return None


def test_the_drawing_step_can_reuse_a_resolved_list():
    from app.core.frame_annotator import annotate_frame

    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    detections = [
        Detection(0, "Person", 0.9, 10, 10, 110, 210),
        Detection(1, "Hardhat", 0.8, 20, 20, 60, 50),
    ]

    resolved = annotator_module.resolve_ppe_conflicts(detections)
    fresh = annotate_frame(frame, detections, [])
    reused = annotate_frame(frame, resolved, [], already_resolved=True)

    # identical pixels: reusing the resolved list changes nothing visible
    assert np.array_equal(fresh, reused)


def test_the_checker_can_reuse_a_resolved_list():
    from app.core.violation_checker import ViolationChecker

    detections = [
        Detection(0, "Person", 0.9, 10, 10, 110, 210),
        Detection(1, "NO-Hardhat", 0.8, 20, 20, 60, 50),
    ]
    resolved = annotator_module.resolve_ppe_conflicts(detections)

    reused = ViolationChecker(persist_seconds=0).check(
        1, resolved, enabled_classes=["helmet"], already_resolved=True
    )
    fresh = ViolationChecker(persist_seconds=0).check(
        1, detections, enabled_classes=["helmet"]
    )

    assert [v.violation_type for v in reused] == [v.violation_type for v in fresh]
