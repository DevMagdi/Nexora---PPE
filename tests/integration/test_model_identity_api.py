"""The API must report the weights that are running, and refuse to run the wrong ones.

Two operator questions are answered here without a log dive: "which checkpoint is this
site serving?" (`/api/v1/meta/system`) and "is it the pinned one?" (a pin that does not
match stops startup instead of warning).
"""

from __future__ import annotations

import hashlib

import pytest

from app.core.config import settings
from app.core.ppe import CANONICAL_CLASS_NAMES
from app.main import create_app


class IdentifiedDetector:
    """A detector that reports an identity, the way the real one does."""

    def __init__(self, identity: dict) -> None:
        self.model_identity = identity
        self.class_names = dict(enumerate(CANONICAL_CLASS_NAMES))

    def detect(self, frame):  # pragma: no cover - not called by these tests
        return []


IDENTITY = {
    "loaded": True,
    "filename": "best_int8.onnx",
    "path": "Model/best_int8.onnx",
    "sha256": "a" * 64,
    "size_bytes": 3678111,
    "backend": "onnx",
    "classes": {"0": "Person", "2": "Hardhat"},
    "pin": {"configured": True, "sha256": "a" * 64, "enforced": True, "matched": True},
}


async def test_meta_system_reports_the_loaded_checkpoint(test_client):
    test_client._transport.app.state.detector = IdentifiedDetector(IDENTITY)

    body = (await test_client.get("/api/v1/meta/system")).json()

    # A swap to an ONNX export must not still report "ppe.pt".
    assert body["model"] == "best_int8.onnx"
    assert body["model_identity"] == IDENTITY


async def test_meta_system_reports_the_identity_without_a_detector(test_client):
    """With no real detector the endpoint reports the configured file, never a fake hash."""
    body = (await test_client.get("/api/v1/meta/system")).json()

    identity = body["model_identity"]
    assert identity["loaded"] is False
    assert identity["sha256"] is None
    # Nothing is loaded, so the filename is null rather than the configured default: the
    # field has one meaning. The configured path is reported separately.
    assert identity["filename"] is None
    assert body["model"] is None
    assert identity["configured_path"] == settings.PPE_MODEL_PATH


async def test_meta_system_identity_requires_auth(anon_client):
    assert (await anon_client.get("/api/v1/meta/system")).status_code == 401


async def test_startup_refuses_to_serve_when_the_pin_does_not_match(tmp_path, monkeypatch):
    """A configured pin that does not match is a refusal, not a warning."""
    weight = tmp_path / "ppe.pt"
    weight.write_bytes(b"a checkpoint nobody pinned")
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(weight))
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "0" * 64)
    # Declared development, so the alert-channel gate is not what stops this startup.
    monkeypatch.setattr(settings, "APP_ENV", "dev")

    app = create_app()

    with pytest.raises(RuntimeError, match="SHA-256"):
        async with app.router.lifespan_context(app):
            pass  # the process must never reach the point of serving requests


async def test_startup_accepts_the_pinned_checkpoint(tmp_path, monkeypatch):
    """The same path with the matching pin gets past the check to the next startup step."""
    weight = tmp_path / "ppe.pt"
    weight.write_bytes(b"the pinned checkpoint")
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(weight))
    monkeypatch.setattr(
        settings, "PPE_MODEL_SHA256", hashlib.sha256(weight.read_bytes()).hexdigest()
    )

    from app.core.detector import require_model_file

    checkpoint = require_model_file()
    assert checkpoint.path == weight.resolve()
    assert checkpoint.sha256 == hashlib.sha256(weight.read_bytes()).hexdigest()


async def test_meta_system_reads_a_real_differently_named_artifact(
    test_client, tmp_path, monkeypatch
):
    """The reviewer's probe: load an ONNX export named ppe_int8_2026-11.onnx, read it back.

    This is the case the old test hid: `/meta/system` answered "ppe.pt" from a constant
    whatever file was live. Here the detector is real (a real ONNX session) and the file
    has a name that is not the default.
    """
    pytest.importorskip("onnxruntime")
    onnx = pytest.importorskip("onnx")
    import hashlib

    import numpy as np

    from app.core.config import settings
    from app.core.detector import PPEDetector
    from app.core.onnx_backend import INPUT_SIZE

    output = np.zeros((1, 4 + 7, 1), dtype=np.float32)
    output[0, :4, 0] = [320.0, 320.0, 100.0, 160.0]
    output[0, 4 + 2, 0] = 0.9  # helmet
    graph = onnx.helper.make_graph(
        [onnx.helper.make_node("Identity", ["weights"], ["output0"])],
        "toy",
        [onnx.helper.make_tensor_value_info("images", onnx.TensorProto.FLOAT, [1, 3, 640, 640])],
        [onnx.helper.make_tensor_value_info("output0", onnx.TensorProto.FLOAT, [1, 11, 1])],
        initializer=[onnx.numpy_helper.from_array(output, "weights")],
    )
    model = onnx.helper.make_model(graph, opset_imports=[onnx.helper.make_opsetid("", 17)])
    path = tmp_path / "ppe_int8_2026-11.onnx"
    onnx.save(model, str(path))

    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr(settings, "PPE_MODEL_BACKEND", "auto")
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "")
    monkeypatch.setattr(
        settings,
        "PPE_ONNX_CLASSES",
        "Person,goggles,helmet,no-goggles,no-helmet,no-vest,vest",
    )
    detector = PPEDetector()
    assert detector.detect(np.zeros((INPUT_SIZE, INPUT_SIZE, 3), dtype=np.uint8))

    test_client._transport.app.state.detector = detector
    body = (await test_client.get("/api/v1/meta/system")).json()
    classes = (await test_client.get("/api/v1/meta/ppe-classes")).json()

    assert body["model"] == "ppe_int8_2026-11.onnx"
    identity = body["model_identity"]
    assert identity["filename"] == "ppe_int8_2026-11.onnx"
    assert identity["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert identity["size_bytes"] == path.stat().st_size
    assert identity["backend"] == "onnx"
    assert identity["classes"] == {
        "0": "Person",
        "1": "Goggles",
        "2": "Hardhat",
        "3": "NO-Goggles",
        "4": "NO-Hardhat",
        "5": "NO-Safety Vest",
        "6": "Safety Vest",
    }
    # Two different questions, two different answers: `model_identity.classes` is the
    # canonical map the loader serves, and `checkpoint_classes` is what the export itself
    # emits. They were the same field until a checkpoint with 25 classes made the
    # difference matter - a report built from the canonical map cannot say what was dropped.
    assert body["checkpoint_classes"] == {
        "0": "Person",
        "1": "goggles",
        "2": "helmet",
        "3": "no-goggles",
        "4": "no-helmet",
        "5": "no-vest",
        "6": "vest",
    }
    assert classes["checkpoint_filename"] == "ppe_int8_2026-11.onnx"
    assert classes["checkpoint_classes"] == body["checkpoint_classes"]
    # And the capability report reads those emitted names: this export carries a goggles
    # pair but no gloves and no boots class at all, so two rules cannot alert with it.
    assert body["rules_that_cannot_alert"] == ["gloves", "boots"]
    assert body["undeclared_checkpoint_classes"] == []
