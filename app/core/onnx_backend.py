"""ONNX Runtime inference for the PPE checkpoint.

The trained model ships as an int8 ONNX export, which is the deployment target: it runs
on plain CPUs without the ultralytics/torch stack. Everything here is deliberately one
place - preprocessing, the YOLOv8 output layout, and the box math - so there is a single
definition to test instead of a second, silently diverging copy.

Model contract: input `images` float32 [1, 3, 640, 640], output `output0` float32
[1, 4 + classes, anchors], class order as configured by PPE_MODEL_CLASSES.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

INPUT_SIZE = 640
PAD_VALUE = 114  # the letterbox grey ultralytics uses, kept identical for parity


def class_column_count(output_shape: Sequence[object]) -> int | None:
    """How many class columns a YOLOv8 output declares, or None when it is dynamic."""
    if len(output_shape) < 2:
        return None
    columns = output_shape[1]
    if not isinstance(columns, int) or columns < 5:
        return None
    return columns - 4


def check_class_map_width(configured_names: Sequence[str], output_shape: Sequence[object]) -> None:
    """Refuse a class map that does not describe the graph.

    A 13-column export decoded with the shipped 7 names dropped every box from column 7
    onward with no log line, no warning and no startup error - a no-gloves violation
    simply never happened. The width is known from the graph, so it is checked once at
    startup instead of being discovered on a site.
    """
    expected = class_column_count(output_shape)
    if expected is None:
        return
    if len(configured_names) != expected:
        raise ValueError(
            f"PPE_ONNX_CLASSES lists {len(configured_names)} class names but the graph "
            f"declares {expected} class columns; every column past the "
            f"{len(configured_names)}th would be dropped silently. List the export's "
            "class names in class-id order."
        )


def letterbox(frame: np.ndarray, size: int = INPUT_SIZE) -> tuple[np.ndarray, float, int, int]:
    """Scale to fit `size`x`size` keeping aspect ratio, pad the rest.

    Returns the padded RGB CHW blob plus the scale and the padding offsets, which are
    what maps a predicted box back onto the original frame.
    """
    import cv2

    height, width = frame.shape[:2]
    scale = min(size / width, size / height)
    new_width, new_height = round(width * scale), round(height * scale)
    resized = cv2.resize(frame, (new_width, new_height), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), PAD_VALUE, dtype=np.uint8)
    top = (size - new_height) // 2
    left = (size - new_width) // 2
    canvas[top : top + new_height, left : left + new_width] = resized
    blob = canvas[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
    return np.ascontiguousarray(blob), scale, left, top


def _nms_per_class(
    xyxy: np.ndarray,
    confidences: np.ndarray,
    class_ids: np.ndarray,
    confidence: float,
    iou_threshold: float,
) -> list[int]:
    """Class-aware NMS, matching what the ultralytics torch path does.

    `cv2.dnn.NMSBoxes` knows nothing about classes, so calling it once over every box lets
    a `helmet` box suppress an overlapping `no-helmet` box and hide a violation. Suppress
    inside each class instead, then keep the survivors in descending confidence order.
    """
    import cv2

    # cv2.dnn.NMSBoxes takes (x, y, width, height), not corners. Handing it corners made
    # every box's width and height the far corner's coordinate, so a box away from the origin
    # covered a far larger rectangle than it should and suppressed neighbours of its own class
    # that do not actually overlap it. Two helmet boxes 33% overlapped were read as 79%
    # overlapped and one of them was dropped.
    widths = xyxy[:, 2] - xyxy[:, 0]
    heights = xyxy[:, 3] - xyxy[:, 1]
    xywh = np.stack([xyxy[:, 0], xyxy[:, 1], widths, heights], axis=1)

    kept: list[int] = []
    for class_id in np.unique(class_ids):
        subset = np.flatnonzero(class_ids == class_id)
        for picked in cv2.dnn.NMSBoxes(
            xywh[subset].tolist(), confidences[subset].tolist(), confidence, iou_threshold
        ):
            kept.append(int(subset[int(picked)]))
    kept.sort(key=lambda index: -float(confidences[index]))
    return kept


def decode(
    output: np.ndarray,
    class_names: dict[int, str],
    confidence: float,
    scale: float,
    left: int,
    top: int,
    frame_width: int,
    frame_height: int,
    iou_threshold: float = 0.45,
) -> list[tuple[int, str, float, int, int, int, int]]:
    """Turn the raw YOLOv8 tensor into (class_id, name, conf, x1, y1, x2, y2) rows.

    `output` is [1, 4 + C, A]: four box values (cx, cy, w, h in input pixels), then one
    score column per class, then A anchors. There is no objectness column - YOLOv8 does
    not emit one, and reading a phantom row here would shift every class by one.
    """

    predictions = np.squeeze(output, axis=0)
    if predictions.ndim != 2 or predictions.shape[0] < 5:
        raise ValueError("Unexpected ONNX output layout; expected [4 + classes, anchors]")
    boxes = predictions[:4].T  # (A, 4) cx, cy, w, h
    scores = predictions[4:].T  # (A, C)
    class_ids = np.argmax(scores, axis=1)
    confidences = scores[np.arange(scores.shape[0]), class_ids]
    keep = confidences >= confidence
    if not np.any(keep):
        return []
    boxes, class_ids, confidences = boxes[keep], class_ids[keep], confidences[keep]

    centers = boxes[:, :2]
    sizes = boxes[:, 2:4]
    offset = np.array([left, top], dtype=np.float32)
    x1y1 = (centers - sizes / 2 - offset) / scale
    x2y2 = (centers + sizes / 2 - offset) / scale
    xyxy = np.concatenate([x1y1, x2y2], axis=1)

    rows: list[tuple[int, str, float, int, int, int, int]] = []
    for index in _nms_per_class(xyxy, confidences, class_ids, confidence, iou_threshold):
        x1, y1, x2, y2 = xyxy[index]
        class_id = int(class_ids[index])
        name = class_names.get(class_id)
        if not name:
            # Only an intentionally ignored class (Mask/NO-Mask) can be missing here: the
            # configured width was checked against the graph at startup.
            continue
        x1 = max(0, min(frame_width, int(round(x1))))
        x2 = max(0, min(frame_width, int(round(x2))))
        y1 = max(0, min(frame_height, int(round(y1))))
        y2 = max(0, min(frame_height, int(round(y2))))
        if x2 <= x1 or y2 <= y1:
            continue
        rows.append((class_id, name, float(confidences[index]), x1, y1, x2, y2))
    return rows
