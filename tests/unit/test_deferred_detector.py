"""The free tier's memory ceiling: the model must not load before something needs it."""

from __future__ import annotations

import app.core.detector as detector_module


def test_deferred_detector_loads_nothing_until_a_detection(monkeypatch):
    built = []

    class FakeDetector:
        model_identity = {"path": "Model/ppe.pt"}

        def __init__(self):
            built.append(1)

        def detect(self, *args, **kwargs):
            return "detected"

    monkeypatch.setattr(detector_module, "PPEDetector", FakeDetector)
    deferred = detector_module.DeferredDetector()

    assert built == []
    assert deferred.loaded is False
    # Reporting the identity is what /meta/system does on every console page; it must not
    # pull the model in.
    assert deferred.model_identity is None
    assert built == []

    assert deferred.detect(object()) == "detected"
    assert built == [1]
    assert deferred.loaded is True
    assert deferred.model_identity == {"path": "Model/ppe.pt"}
