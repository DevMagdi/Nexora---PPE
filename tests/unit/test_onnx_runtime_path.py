"""The ONNX path is a supported option, so it is tested against a real ONNX session.

`onnxruntime` was in no requirements file and `PPE_ONNX_CLASSES` was in no document,
which made the int8 path a code path rather than something a site could choose. These
tests load a real (tiny) ONNX graph through `PPEDetector`, so the option that the docs
now describe is the option the suite exercises.
"""

from __future__ import annotations

import hashlib
import sys

import numpy as np
import pytest

onnx = pytest.importorskip("onnx")
ort = pytest.importorskip("onnxruntime")

from app.core.config import settings  # noqa: E402
from app.core.detector import PPEDetector  # noqa: E402
from app.core.onnx_backend import INPUT_SIZE  # noqa: E402
from app.core.ppe import canonical_class_name  # noqa: E402

# The trained export's order, which is also the PPE_ONNX_CLASSES default.
TRAINED_ORDER = ["Person", "goggles", "helmet", "no-goggles", "no-helmet", "no-vest", "vest"]


def _write_toy_graph(path, *, anchors: int = 2, classes: int = 7) -> None:
    """A YOLOv8-shaped ONNX file: input `images`, output `output0` [1, 4 + C, A]."""
    output = np.zeros((1, 4 + classes, anchors), dtype=np.float32)
    output[0, :4, 0] = [320.0, 320.0, 120.0, 200.0]
    output[0, 4 + 2, 0] = 0.90  # helmet
    output[0, :4, 1] = [100.0, 100.0, 60.0, 60.0]
    output[0, 4 + 6, 1] = 0.80  # vest

    graph = onnx.helper.make_graph(
        [onnx.helper.make_node("Identity", ["weights"], ["output0"])],
        "toy-yolov8",
        [onnx.helper.make_tensor_value_info("images", onnx.TensorProto.FLOAT, [1, 3, 640, 640])],
        [
            onnx.helper.make_tensor_value_info(
                "output0", onnx.TensorProto.FLOAT, [1, 4 + classes, anchors]
            )
        ],
        initializer=[onnx.numpy_helper.from_array(output, "weights")],
    )
    model = onnx.helper.make_model(graph, opset_imports=[onnx.helper.make_opsetid("", 17)])
    onnx.save(model, str(path))


@pytest.fixture
def onnx_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "best_int8.onnx"
    _write_toy_graph(path)
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr(settings, "PPE_MODEL_BACKEND", "auto")
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "")
    monkeypatch.setattr(settings, "PPE_ONNX_CLASSES", ",".join(TRAINED_ORDER))
    return path


def test_an_onnx_checkpoint_loads_and_detects_through_the_shared_detector(onnx_checkpoint):
    detector = PPEDetector()

    frame = np.zeros((INPUT_SIZE, INPUT_SIZE, 3), dtype=np.uint8)
    detections = detector.detect(frame)

    assert detector.backend == "onnx"
    assert {detection.class_name for detection in detections} == {"Hardhat", "Safety Vest"}


def test_the_onnx_path_reports_its_identity_like_the_torch_path(onnx_checkpoint):
    detector = PPEDetector()

    identity = detector.model_identity

    assert identity["backend"] == "onnx"
    assert identity["filename"] == "best_int8.onnx"
    assert identity["sha256"] == hashlib.sha256(onnx_checkpoint.read_bytes()).hexdigest()
    assert identity["classes"] == {
        str(index): canonical_class_name(name) or name for index, name in enumerate(TRAINED_ORDER)
    }


def test_the_onnx_path_is_held_to_the_configured_pin(onnx_checkpoint, monkeypatch):
    digest = hashlib.sha256(onnx_checkpoint.read_bytes()).hexdigest()
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", digest)

    identity = PPEDetector().model_identity

    assert identity["pin"] == {
        "configured": True,
        "sha256": digest,
        "enforced": True,
        "matched": True,
    }


def test_a_missing_onnx_runtime_says_how_to_install_it(onnx_checkpoint, monkeypatch):
    monkeypatch.setitem(sys.modules, "onnxruntime", None)

    with pytest.raises(RuntimeError, match="onnxruntime"):
        PPEDetector()


def test_the_class_map_comes_from_ppe_onnx_classes(onnx_checkpoint, monkeypatch):
    """Reordering PPE_ONNX_CLASSES renames the class ids, which is the documented contract."""
    monkeypatch.setattr(
        settings,
        "PPE_ONNX_CLASSES",
        ",".join(["Person", "vest", "helmet", "no-helmet", "no-vest", "goggles", "no-goggles"]),
    )

    detector = PPEDetector()
    frame = np.zeros((INPUT_SIZE, INPUT_SIZE, 3), dtype=np.uint8)
    detections = detector.detect(frame)

    # Class id 2 is now `helmet` and class id 6 is `no-goggles`, so the second box is a
    # negative goggle rule rather than a vest.
    assert {detection.class_name for detection in detections} == {"Hardhat", "NO-Goggles"}


def test_a_class_map_narrower_than_the_graph_is_refused_at_startup(tmp_path, monkeypatch):
    """A 13-column export decoded with 7 names used to drop columns 7-12 silently."""
    path = tmp_path / "ppe_13.onnx"
    _write_toy_graph(path, anchors=2, classes=13)
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr(settings, "PPE_MODEL_BACKEND", "auto")
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "")
    monkeypatch.setattr(settings, "PPE_ONNX_CLASSES", ",".join(TRAINED_ORDER))

    with pytest.raises(ValueError) as error:
        PPEDetector()

    message = str(error.value)
    assert "PPE_ONNX_CLASSES lists 7" in message
    assert "13 class columns" in message


def test_the_graph_width_and_the_configured_names_can_agree(tmp_path, monkeypatch):
    path = tmp_path / "ppe_13_ok.onnx"
    _write_toy_graph(path, anchors=2, classes=13)
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr(settings, "PPE_MODEL_BACKEND", "auto")
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "")
    monkeypatch.setattr(
        settings,
        "PPE_ONNX_CLASSES",
        ",".join([*TRAINED_ORDER, "gloves", "no-gloves", "boots", "no-boots", "mask", "no-mask"]),
    )

    detector = PPEDetector()

    assert detector.backend == "onnx"
