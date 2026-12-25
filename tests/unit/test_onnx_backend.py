"""The int8 ONNX path is the deployment target, so its layout contract gets a test.

Every assertion here is about one of the two places where an ONNX export silently
disagrees with a torch model: the letterbox (preprocessing and the reverse mapping of
boxes onto the original frame) and the output tensor layout (YOLOv8 emits
`[1, 4 + classes, anchors]` with no objectness row, so a decoder that assumes one shifts
every class by one - which would label a helmeted worker as no-helmet).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.core import model_policy
from app.core.config import settings
from app.core.detector import PPEDetector
from app.core.onnx_backend import INPUT_SIZE, PAD_VALUE, decode, letterbox

TRAINED_ORDER = {
    0: "Person",
    1: "goggles",
    2: "helmet",
    3: "no-goggles",
    4: "no-helmet",
    5: "no-vest",
    6: "vest",
}


def _empty_output(anchors: int = 1, classes: int = 7) -> np.ndarray:
    """A YOLOv8-shaped tensor: 4 box values then one score column per class."""
    output = np.zeros((1, 4 + classes, anchors), dtype=np.float32)
    return output


def test_letterbox_pads_wide_frame_to_square_and_keeps_aspect() -> None:
    frame = np.zeros((480, 640, 3), dtype=np.uint8)

    blob, scale, left, top = letterbox(frame)

    assert blob.shape == (1, 3, INPUT_SIZE, INPUT_SIZE)
    assert blob.dtype == np.float32
    assert scale == pytest.approx(1.0)
    assert (left, top) == (0, 80)
    # The padding band must be the grey ultralytics uses, or boxes near the edge drift.
    assert np.allclose(blob[0, :, 0, 0], PAD_VALUE / 255.0)


def test_letterbox_round_trip_maps_a_box_back_onto_the_original_frame() -> None:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    blob, scale, left, top = letterbox(frame)
    assert blob.shape == (1, 3, INPUT_SIZE, INPUT_SIZE)
    assert scale == pytest.approx(0.5)
    assert (left, top) == (0, 140)

    # A box at (200, 100)-(400, 300) in the original frame, expressed in padded pixels.
    x1, y1, x2, y2 = 200, 100, 400, 300
    cx = (x1 + x2) / 2 * scale + left
    cy = (y1 + y2) / 2 * scale + top
    width = (x2 - x1) * scale
    height = (y2 - y1) * scale
    output = _empty_output()
    output[0, :4, 0] = [cx, cy, width, height]
    output[0, 4 + 2, 0] = 0.9  # helmet

    rows = decode(output, TRAINED_ORDER, 0.45, scale, left, top, 1280, 720)

    assert len(rows) == 1
    _, name, confidence, dx1, dy1, dx2, dy2 = rows[0]
    assert name == "helmet"
    assert confidence == pytest.approx(0.9, abs=1e-6)
    assert (dx1, dy1, dx2, dy2) == pytest.approx((x1, y1, x2, y2), abs=1.0)


def test_decode_reads_the_class_row_without_a_phantom_objectness_column() -> None:
    """Class index 5 must come out as `no-vest`, not shifted by one to `vest`."""
    output = _empty_output(anchors=2)
    output[0, :4, 0] = [320, 320, 100, 100]
    output[0, 4 + 5, 0] = 0.88

    rows = decode(output, TRAINED_ORDER, 0.45, 1.0, 0, 0, 640, 640)

    assert len(rows) == 1
    class_id, name, _, _, _, _, _ = rows[0]
    assert class_id == 5
    assert name == "no-vest"


def test_decode_rejects_a_layout_that_is_not_yolov8() -> None:
    bad = np.zeros((1, 3, 10), dtype=np.float32)

    with pytest.raises(ValueError, match="Unexpected ONNX output layout"):
        decode(bad, TRAINED_ORDER, 0.45, 1.0, 0, 0, 640, 640)


def test_decode_drops_predictions_below_the_confidence_floor() -> None:
    output = _empty_output()
    output[0, :4, 0] = [320, 320, 100, 100]
    output[0, 4 + 0, 0] = 0.30

    assert decode(output, TRAINED_ORDER, 0.45, 1.0, 0, 0, 640, 640) == []


def test_decode_applies_nms_per_class_only() -> None:
    output = _empty_output(anchors=3)
    # Two nearly identical `helmet` boxes overlap; NMS keeps one of them.
    output[0, :4, 0] = [320, 320, 100, 100]
    output[0, 4 + 2, 0] = 0.90
    output[0, :4, 1] = [322, 322, 100, 100]
    output[0, 4 + 2, 1] = 0.80
    # A `no-helmet` box in the same place is a different class and must survive.
    output[0, :4, 2] = [320, 320, 100, 100]
    output[0, 4 + 4, 2] = 0.70

    rows = decode(output, TRAINED_ORDER, 0.45, 1.0, 0, 0, 640, 640)

    names = sorted(name for _, name, _, _, _, _, _ in rows)
    assert names == ["helmet", "no-helmet"]


def test_nms_measures_the_boxes_it_is_given() -> None:
    """NMS must compare corners, not corners-as-sizes.

    Two helmet boxes 33% overlapped, well under the 0.45 threshold: both are real people and
    both must survive. Fed to OpenCV as if the far corner's coordinate were the box's width
    and height, the same pair reads as 79% overlapped and one of them is suppressed.
    """
    output = _empty_output(anchors=2)
    output[0, :4, 0] = [300, 300, 80, 80]
    output[0, 4 + 2, 0] = 0.90
    output[0, :4, 1] = [340, 300, 80, 80]
    output[0, 4 + 2, 1] = 0.85

    rows = decode(output, TRAINED_ORDER, 0.45, 1.0, 0, 0, 640, 640)

    assert [name for _, name, _, _, _, _, _ in rows] == ["helmet", "helmet"]
    boxes = sorted((x1, y1, x2, y2) for _, _, _, x1, y1, x2, y2 in rows)
    assert boxes == [(260, 260, 340, 340), (300, 260, 380, 340)]


def test_backend_selection_follows_the_suffix_and_can_be_pinned(monkeypatch) -> None:
    monkeypatch.setattr(settings, "PPE_MODEL_BACKEND", "auto")
    assert PPEDetector._select_backend(Path("/models/best_int8.onnx")) == "onnx"
    assert PPEDetector._select_backend(Path("/models/ppe.pt")) == "torch"

    monkeypatch.setattr(settings, "PPE_MODEL_BACKEND", "torch")
    assert PPEDetector._select_backend(Path("/models/best_int8.onnx")) == "torch"

    # A forced onnx backend on a PyTorch checkpoint is a configuration mistake: it used
    # to load, fail inside onnxruntime, and answer with "install onnxruntime".
    monkeypatch.setattr(settings, "PPE_MODEL_BACKEND", "onnx")
    with pytest.raises(ValueError, match="needs an .onnx export"):
        PPEDetector._select_backend(Path("/models/ppe.pt"))


def test_onnx_class_order_defaults_to_the_trained_export() -> None:
    assert settings.onnx_class_names == TRAINED_ORDER


def test_model_policy_accepts_an_onnx_checkpoint(tmp_path) -> None:
    checkpoint = tmp_path / "best_int8.onnx"
    checkpoint.write_bytes(b"not-a-real-graph")

    assert model_policy.validate_model_path(str(checkpoint)) == checkpoint.resolve()
    assert ".onnx" in model_policy.ALLOWED_SUFFIXES


def test_model_policy_still_rejects_unified_and_remote_references_for_onnx(tmp_path) -> None:
    with pytest.raises(ValueError):
        model_policy.validate_model_path(str(tmp_path / "ppe_unified_best.onnx"))
    with pytest.raises(ValueError):
        model_policy.validate_model_path("https://example.test/best_int8.onnx")
