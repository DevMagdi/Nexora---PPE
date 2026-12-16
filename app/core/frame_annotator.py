from __future__ import annotations

import cv2
import numpy as np

from app.core.detector import Detection
from app.core.postprocess import resolve_ppe_conflicts


def draw_text_with_background(
    frame: np.ndarray,
    text: str,
    position: tuple[int, int],
    font_scale: float = 0.4,
    color: tuple[int, int, int] = (255, 255, 255),
    thickness: int = 1,
    bg_color: tuple[int, int, int] = (43, 27, 17),
    alpha: float = 0.7,
    padding: int = 5,
) -> None:
    font = cv2.FONT_HERSHEY_SIMPLEX
    text_size = cv2.getTextSize(text, font, font_scale, thickness)[0]
    text_width, text_height = text_size
    x, y = position

    overlay = frame.copy()
    cv2.rectangle(
        overlay,
        (x - padding, y - text_height - padding),
        (x + text_width + padding, y + padding),
        bg_color,
        -1,
    )
    cv2.addWeighted(overlay, alpha, frame, 1 - alpha, 0, frame)
    cv2.putText(frame, text, (x, y), font, font_scale, color, thickness)


def fit_letterbox(
    frame: np.ndarray, max_width: int = 640, max_height: int = 480
) -> np.ndarray:
    """Fit the frame inside the preview box, keeping its aspect ratio.

    Stretching a 16:9 camera into 4:3 squashes every box vertically, so the preview
    showed a person shaped differently from the evidence frame saved on disk. Scaling
    to fit and padding with black bars keeps geometry honest: one pixel in the preview
    is the same shape as one pixel in the source.
    """
    height, width = frame.shape[:2]
    if width <= 0 or height <= 0:
        return np.zeros((max_height, max_width, 3), dtype=np.uint8)
    scale = min(max_width / width, max_height / height)
    new_width = max(1, min(max_width, round(width * scale)))
    new_height = max(1, min(max_height, round(height * scale)))
    resized = cv2.resize(frame, (new_width, new_height), interpolation=cv2.INTER_AREA)
    if new_width == max_width and new_height == max_height:
        return resized
    canvas = np.zeros((max_height, max_width, 3), dtype=np.uint8)
    top = (max_height - new_height) // 2
    left = (max_width - new_width) // 2
    canvas[top : top + new_height, left : left + new_width] = resized
    return canvas


def annotate_frame(
    frame: np.ndarray,
    detections: list[Detection],
    stats_lines: list[str],
    show_alert_sent: bool = False,
    *,
    already_resolved: bool = False,
) -> np.ndarray:
    """Draw the detections. Pass already_resolved=True when the caller has resolved
    conflicts once for this frame; the resolution is deterministic and idempotent, so
    repeating it only costs time on every frame of every camera."""
    annotated = frame.copy()

    for det in detections if already_resolved else resolve_ppe_conflicts(detections):
        cv2.rectangle(annotated, (det.x1, det.y1), (det.x2, det.y2), det.color, 2)
        label = f"{det.class_name} ({det.confidence:.2f})"

        draw_text_with_background(
            annotated,
            label,
            (
                max(2, det.x1),
                min(frame.shape[0] - 8, det.y2 - 8)
                if det.class_name == "Person"
                else max(16, det.y1 - 10),
            ),
            font_scale=0.4,
            color=det.color,
            bg_color=(43, 27, 17),
            alpha=0.8,
            padding=4,
        )

    for i, text in enumerate(stats_lines[:6]):  # max 6 lines
        draw_text_with_background(
            annotated,
            text,
            (10, 30 + i * 28),
            font_scale=0.5,
            color=(255, 255, 255),
            bg_color=(43, 27, 17),
            alpha=0.7,
            padding=5,
        )

    if show_alert_sent:
        draw_text_with_background(
            annotated,
            "Alert Sent",
            (annotated.shape[1] - 110, 30),
            font_scale=0.5,
            color=(148, 179, 126),
            bg_color=(43, 27, 17),
            alpha=0.8,
            padding=5,
        )

    return annotated
