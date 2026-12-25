"""A deployment that installs the web profile starts, and refuses detection only when asked.

requirements/web.txt carries the application runtime and no model runtime at all. Startup is
what made that impossible: ``create_app`` builds the camera manager, the camera manager hands
``detector.detect`` to the shared inference queue before a single frame exists, and reading
that attribute loaded the checkpoint. On a host with no torch the load raises
``DetectionUnavailable``, the lifespan dies, and uvicorn exits - so the console, the queue and
every read went down with a feature they never touched.

The rule these tests hold: reading ``detect`` is wiring, calling it is detection. The first
must never need the model; the second must say, in the same sentence the routes use, that this
deployment cannot detect.
"""

from __future__ import annotations

import pytest

from app.core import detector as detector_module


def _refuse_to_load(monkeypatch):
    """Make the model unbuildable, the way the web profile is: no runtime, no checkpoint."""

    def unavailable():
        raise detector_module.DetectionUnavailable(
            "Detection is not enabled on this deployment: install requirements/onnx.txt or "
            "requirements/base.txt and set PPE_MODEL_PATH"
        )

    monkeypatch.setattr(detector_module, "PPEDetector", unavailable)


def test_reading_detect_does_not_load_the_model(monkeypatch):
    _refuse_to_load(monkeypatch)
    deferred = detector_module.DeferredDetector()

    detect = deferred.detect  # wiring, not detection: this line used to raise

    assert callable(detect)
    assert deferred.loaded is False


def test_calling_detect_without_a_model_says_so(monkeypatch):
    _refuse_to_load(monkeypatch)
    deferred = detector_module.DeferredDetector()

    with pytest.raises(detector_module.DetectionUnavailable) as refusal:
        deferred.detect(object())

    assert "Detection is not enabled on this deployment" in str(refusal.value)
    assert deferred.loaded is False


def test_camera_manager_is_constructible_without_a_model(monkeypatch):
    from app.camera.manager import CameraManager

    _refuse_to_load(monkeypatch)

    manager = CameraManager(detector_module.DeferredDetector())

    assert manager.detector.loaded is False
