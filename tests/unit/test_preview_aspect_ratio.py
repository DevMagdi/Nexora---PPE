"""The preview must keep the camera's shape.

Every frame was resized straight to 640x480. A 16:9 camera was therefore squashed
vertically: a person in the preview was visibly fatter than in the evidence frame saved
on disk, and a box drawn on the preview did not correspond to the same place in the
saved image. The preview is now scaled to fit and letterboxed.
"""

from __future__ import annotations

import asyncio

import cv2
import numpy as np
import pytest

from app.camera.manager import CameraManager
from app.core.frame_annotator import fit_letterbox


def _content_box(image: np.ndarray) -> tuple[int, int, int, int]:
    # A letterbox bar is black; JPEG ringing makes "exactly zero" unreliable, so use a
    # brightness threshold instead of any().
    mask = image.max(axis=2) > 12
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    return int(rows.min()), int(rows.max()), int(cols.min()), int(cols.max())


@pytest.mark.parametrize(
    ("shape", "expected_rows", "expected_cols"),
    [
        ((1080, 1920, 3), (60, 419), (0, 639)),  # 16:9 -> bars top and bottom
        ((720, 1280, 3), (60, 419), (0, 639)),
        ((480, 640, 3), (0, 479), (0, 639)),  # 4:3 -> no bars at all
        ((640, 480, 3), (0, 479), (140, 499)),  # portrait -> bars left and right
    ],
)
def test_letterbox_keeps_the_source_aspect_ratio(shape, expected_rows, expected_cols):
    out = fit_letterbox(np.full(shape, 180, np.uint8), 640, 480)

    assert out.shape == (480, 640, 3)
    rows, cols = _content_box(out)[:2], _content_box(out)[2:]
    assert rows == expected_rows
    assert cols == expected_cols


def test_a_16_by_9_source_is_not_stretched_into_4_by_3():
    source = np.full((1080, 1920, 3), 40, np.uint8)
    cv2.rectangle(source, (100, 100), (300, 500), (255, 255, 255), -1)  # 200x400 box

    out = fit_letterbox(source, 640, 480)

    top, bottom, left, right = _content_box(out)
    content_height = bottom - top + 1
    # 1080 * (640/1920) = 360 content rows, so the box scales by the same factor
    assert content_height == 360
    mask = out.max(axis=2) > 150  # only the white rectangle
    box_rows = np.where(mask[:, 66])[0]  # inside the scaled rectangle
    assert box_rows.max() - box_rows.min() + 1 == pytest.approx(400 * 360 / 1080, abs=2)


def test_the_degenerate_case_returns_a_blank_canvas():
    out = fit_letterbox(np.zeros((0, 0, 3), np.uint8), 640, 480)

    assert out.shape == (480, 640, 3)
    assert not out.any()


class _Source:
    def __init__(self, frame):
        self.frame = frame
        self.released = False

    async def connect(self) -> bool:
        return True

    async def read_frame(self):
        await asyncio.sleep(0.005)
        return self.frame

    async def release(self) -> None:
        self.released = True


class _Detector:
    def detect(self, frame):
        return []


@pytest.mark.parametrize(
    ("height", "width", "content_height"),
    [(1080, 1920, 360), (480, 640, 480), (720, 960, 480)],
)
async def test_the_streamed_preview_keeps_the_camera_shape(
    monkeypatch, height, width, content_height
):
    source = _Source(np.full((height, width, 3), 120, np.uint8))
    manager = CameraManager(_Detector())
    monkeypatch.setattr(manager, "_build_source", lambda *_a, **_k: source)

    assert await manager.start_camera(1, "rtsp", "rtsp://192.168.10.20/live") is True
    entry = manager._entries[1]
    for _ in range(40):
        if entry.latest_frame:
            break
        await asyncio.sleep(0.01)

    frame = cv2.imdecode(np.frombuffer(entry.latest_frame, np.uint8), cv2.IMREAD_COLOR)
    assert frame.shape == (480, 640, 3)
    top, bottom, _left, _right = _content_box(frame)
    assert bottom - top + 1 == pytest.approx(content_height, abs=2)

    await manager.stop()
