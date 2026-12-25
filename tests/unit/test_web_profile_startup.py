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


def test_reporting_attributes_answer_without_loading(monkeypatch):
    """The console asks what the model can do on every page, so the answer cannot need it."""
    _refuse_to_load(monkeypatch)
    deferred = detector_module.DeferredDetector()

    for name in ("class_names", "checkpoint_class_names", "model_identity", "backend"):
        assert getattr(deferred, name) is None, name

    assert deferred.loaded is False


def test_capability_report_says_detection_is_not_enabled(monkeypatch):
    """No model is a state a screen can state, not a 500 a screen has to survive."""
    from app.core.model_status import capability_report

    _refuse_to_load(monkeypatch)

    def no_checkpoint(*args, **kwargs):
        raise FileNotFoundError("Required industrial weights are missing: /nonexistent.pt")

    monkeypatch.setattr(detector_module, "require_model_file", no_checkpoint)
    detector_module.detection_availability.cache_clear()
    try:
        report = capability_report(detector_module.DeferredDetector())
    finally:
        detector_module.detection_availability.cache_clear()

    assert report["detection"]["enabled"] is False
    assert "nonexistent.pt" in report["detection"]["reason"]


def test_a_camera_rule_check_answers_without_a_model(monkeypatch):
    """The camera list asks which rules these weights can raise; with no weights it asks nothing."""
    from app.core.model_status import rules_the_checkpoint_cannot_alert

    _refuse_to_load(monkeypatch)

    assert rules_the_checkpoint_cannot_alert(detector_module.DeferredDetector(), ["helmet"]) == []
