"""Was the camera moved? A moved camera makes every zone on it wrong.

A zone is a polygon in normalized frame coordinates. It means "the packing line" only
as long as the camera points at the packing line. One knock, one cleaning crew, one
loosened bracket, and the product is measuring the wrong area while still reporting
confident numbers, which is worse than reporting nothing.

The check compares the live view with a small stored reference of the same view, block
by block, using zero-normalized cross correlation. That choice survives the things
that legitimately change a picture and still catches a moved camera:

- overall brightness or contrast changes (cloud, lamp, sunset) leave the correlation of
  a block almost untouched, because each block is compared with its own mean removed,
- people, forklifts and trucks move: the caller passes their boxes and the blocks they
  cover are ignored, because those blocks are supposed to change,
- a real move shifts the structure of the whole frame, so most remaining blocks stop
  correlating at once.

The result is the fraction of blocks that no longer match. The caller decides the
threshold and requires it to persist. This is deliberately conservative: it flags the
zones for a person to confirm, and it never re-baselines itself onto the new view.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import cv2
import numpy as np

REFERENCE_WIDTH = 160
_GRID_COLUMNS = 8
_GRID_ROWS = 6
# A block whose correlation with the reference falls below this has changed structure.
BLOCK_CORRELATION_CUTOFF = 0.75
# A block with no texture in either image carries no evidence; it is not counted.
MIN_BLOCK_STD = 3.0
_EPSILON = 1e-6


def _thumbnail(frame: np.ndarray, width: int = REFERENCE_WIDTH) -> np.ndarray:
    if frame is None or getattr(frame, "size", 0) == 0:
        raise ValueError("Cannot build a view reference from an empty frame")
    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    height, current_width = gray.shape[:2]
    if current_width <= 0 or height <= 0:
        raise ValueError("Frame has no usable size")
    scaled_height = max(1, round(height * width / current_width))
    resized = cv2.resize(gray, (width, scaled_height), interpolation=cv2.INTER_AREA)
    # A light blur on both sides makes the comparison ignore encoder noise (the live
    # frame is H.264, the reference is stored) without hiding a moved camera.
    return cv2.GaussianBlur(resized, (3, 3), 0)


def make_thumbnail(frame: np.ndarray) -> np.ndarray:
    """The comparison-sized view of one frame; also the input for a re-baseline."""
    return _thumbnail(frame)


def encode_thumbnail(thumb: np.ndarray) -> bytes:
    # Lossless: a JPEG reference would add block artifacts that score as a changed view.
    ok, buffer = cv2.imencode(".png", thumb)
    if not ok:
        raise ValueError("Could not encode the camera view reference")
    return buffer.tobytes()


def encode_reference(frame: np.ndarray) -> bytes:
    """A compact grayscale reference of the current view, stored with the camera."""
    return encode_thumbnail(_thumbnail(frame))


def decode_reference(payload: bytes | None) -> np.ndarray | None:
    if not payload:
        return None
    data = np.frombuffer(payload, dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)


def _block_bounds(rows: int, columns: int) -> list[tuple[int, int, int, int]]:
    block_rows = max(1, rows // _GRID_ROWS)
    block_columns = max(1, columns // _GRID_COLUMNS)
    bounds = []
    for row in range(_GRID_ROWS):
        y1 = row * block_rows
        y2 = rows if row == _GRID_ROWS - 1 else y1 + block_rows
        if y2 <= y1:
            continue
        for column in range(_GRID_COLUMNS):
            x1 = column * block_columns
            x2 = columns if column == _GRID_COLUMNS - 1 else x1 + block_columns
            if x2 <= x1:
                continue
            bounds.append((y1, y2, x1, x2))
    return bounds


def _covered_blocks(
    boxes: Iterable[Sequence[float]] | None,
    frame_shape: tuple[int, int],
    reference_shape: tuple[int, int],
) -> set[tuple[int, int, int, int]]:
    """Blocks touched by a moving object, in reference-thumbnail coordinates."""
    if not boxes:
        return set()
    frame_height, frame_width = frame_shape
    ref_height, ref_width = reference_shape
    if frame_height <= 0 or frame_width <= 0:
        return set()
    scale_x = ref_width / frame_width
    scale_y = ref_height / frame_height
    bounds = _block_bounds(ref_height, ref_width)
    covered: set[tuple[int, int, int, int]] = set()
    for box in boxes:
        try:
            x1, y1, x2, y2 = (float(value) for value in box[:4])
        except (TypeError, ValueError):
            continue
        bx1, bx2 = sorted((x1 * scale_x, x2 * scale_x))
        by1, by2 = sorted((y1 * scale_y, y2 * scale_y))
        for bounds_item in bounds:
            by_a, by_b, bx_a, bx_b = bounds_item
            if bx2 <= bx_a or bx1 >= bx_b or by2 <= by_a or by1 >= by_b:
                continue
            covered.add(bounds_item)
    return covered


def change_fraction(
    reference: np.ndarray,
    frame: np.ndarray,
    ignore_boxes: Iterable[Sequence[float]] | None = None,
) -> float:
    """Fraction of structurally changed blocks (0..1), ignoring moving objects."""
    current = _thumbnail(frame, width=reference.shape[1])
    if current.shape != reference.shape:
        current = cv2.resize(current, (reference.shape[1], reference.shape[0]))
    ref = reference.astype(np.float32)
    cur = current.astype(np.float32)
    covered = _covered_blocks(ignore_boxes, frame.shape[:2], reference.shape)
    changed = 0
    total = 0
    for bounds in _block_bounds(*reference.shape):
        if bounds in covered:
            continue
        y1, y2, x1, x2 = bounds
        a = ref[y1:y2, x1:x2]
        b = cur[y1:y2, x1:x2]
        if a.size == 0 or b.size == 0:
            continue
        if float(a.std()) < MIN_BLOCK_STD and float(b.std()) < MIN_BLOCK_STD:
            continue
        total += 1
        am = a - a.mean()
        bm = b - b.mean()
        denominator = float(np.sqrt((am * am).sum()) * np.sqrt((bm * bm).sum()))
        correlation = float((am * bm).sum() / denominator) if denominator > _EPSILON else 0.0
        if correlation < BLOCK_CORRELATION_CUTOFF:
            changed += 1
    return changed / total if total else 0.0


def is_view_changed(
    reference: np.ndarray,
    frame: np.ndarray,
    threshold: float,
    ignore_boxes: Iterable[Sequence[float]] | None = None,
) -> tuple[bool, float]:
    fraction = change_fraction(reference, frame, ignore_boxes=ignore_boxes)
    return fraction >= threshold, fraction


__all__ = [
    "BLOCK_CORRELATION_CUTOFF",
    "REFERENCE_WIDTH",
    "change_fraction",
    "decode_reference",
    "encode_reference",
    "encode_thumbnail",
    "is_view_changed",
    "make_thumbnail",
]
