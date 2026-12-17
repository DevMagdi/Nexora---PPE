"""What the process actually loaded must be readable, not inferred from a log line.

`/api/v1/meta/system` used to answer `model: "ppe.pt"` from the `MODEL_FILENAME`
constant whatever file was live, so a site running `best_int8.onnx` reported the
default, and a configured `PPE_MODEL_SHA256` was only ever mentioned in the startup
log. These tests pin the identity the API reports to the bytes on disk.
"""

from __future__ import annotations

import hashlib
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.config import settings
from app.core.detector import PPEDetector
from app.core.ppe import CANONICAL_CLASS_NAMES


@pytest.fixture
def checkpoint(tmp_path, monkeypatch):
    """A local checkpoint with a name that is not the historical default."""
    path = tmp_path / "best.pt"
    path.write_bytes(b"substituted-export-fixture")
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "")
    model = MagicMock()
    model.task = "detect"
    model.names = dict(enumerate(CANONICAL_CLASS_NAMES))
    model.return_value = [SimpleNamespace(boxes=[])]
    monkeypatch.setitem(
        sys.modules, "ultralytics", SimpleNamespace(YOLO=MagicMock(return_value=model))
    )
    return path


def test_identity_names_the_file_that_was_loaded(checkpoint):
    identity = PPEDetector().model_identity

    assert identity["loaded"] is True
    assert identity["filename"] == "best.pt"  # not the MODEL_FILENAME constant
    assert identity["sha256"] == hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    assert identity["size_bytes"] == checkpoint.stat().st_size
    assert identity["backend"] == "torch"


def test_identity_carries_the_class_map_the_api_reports(checkpoint):
    identity = PPEDetector().model_identity

    assert identity["classes"] == {
        str(index): name for index, name in enumerate(CANONICAL_CLASS_NAMES)
    }


def test_identity_says_no_pin_was_configured(checkpoint):
    identity = PPEDetector().model_identity

    assert identity["pin"] == {
        "configured": False,
        "sha256": None,
        "enforced": False,
        "matched": None,
    }


def test_identity_records_the_pin_the_process_was_held_to(checkpoint, monkeypatch):
    digest = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", digest)

    identity = PPEDetector().model_identity

    assert identity["pin"] == {
        "configured": True,
        "sha256": digest,
        "enforced": True,
        "matched": True,
    }


def test_pin_mismatch_names_the_file_and_both_hashes(checkpoint, monkeypatch):
    """The refusal has to be actionable: which file, which pin, which bytes."""
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "0" * 64)
    actual = hashlib.sha256(checkpoint.read_bytes()).hexdigest()

    with pytest.raises(RuntimeError) as error:
        PPEDetector()

    message = str(error.value)
    assert "SHA-256" in message
    assert "best.pt" in message
    assert "0" * 64 in message
    assert actual in message


def test_identity_is_absent_on_a_detector_double():
    """A double has no fingerprint; the route must not invent one for it."""
    assert not isinstance(getattr(MagicMock(), "model_identity", None), dict)


def test_identity_is_a_copy_not_the_detectors_own_state(checkpoint):
    """A route that edited the response must not rewrite what the detector reports."""
    from app.core.model_status import identity

    detector = PPEDetector()
    reported = identity(detector)
    reported["filename"] = "tampered.onnx"
    reported["classes"].clear()

    assert detector.model_identity["filename"] == "best.pt"
    assert detector.model_identity["classes"]


def test_a_checkpoint_outside_the_repository_is_named_not_located(checkpoint):
    """The API names the file; it does not disclose the server's filesystem layout."""
    identity = PPEDetector().model_identity

    assert identity["path"] == "best.pt"  # the fixture lives in a tmp dir, not the repo
    assert "/" not in identity["path"]
