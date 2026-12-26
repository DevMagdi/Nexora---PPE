from __future__ import annotations

import hashlib
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from app.core.config import settings
from app.core.detector import (
    PPEDetector,
    require_model_file,
    validate_class_names,
)
from app.core.model_policy import (
    MODEL_FILENAME,
    MODEL_POLICY_STATEMENT,
    REPO_ROOT,
    validate_model_path,
)
from app.core.ppe import CANONICAL_CLASS_NAMES


def test_relative_model_path_is_independent_of_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert validate_model_path(f"Model/{MODEL_FILENAME}") == REPO_ROOT / "Model" / MODEL_FILENAME


def test_missing_weights_fail_before_import_or_download(tmp_path, monkeypatch):
    path = tmp_path / MODEL_FILENAME
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    with pytest.raises(FileNotFoundError, match="no fallback"):
        PPEDetector()
    assert not path.exists()


def test_empty_weights_fail_fast(tmp_path):
    path = tmp_path / MODEL_FILENAME
    path.touch()
    with pytest.raises(RuntimeError, match="empty"):
        require_model_file(str(path))


def test_symlink_cannot_redirect_to_a_non_checkpoint(tmp_path):
    target = tmp_path / "unapproved.bin"
    target.write_bytes(b"unapproved")
    path = tmp_path / MODEL_FILENAME
    path.symlink_to(target)
    # The name is no longer the gate (any local .pt may be the approved weight), but a
    # symlink still cannot smuggle in a file that is not a .pt checkpoint.
    with pytest.raises(ValueError, match="checkpoint"):
        require_model_file(str(path))


def test_symlink_to_unified_weight_is_rejected_as_unified(tmp_path):
    target = tmp_path / "ppe_unified_best.pt"
    target.write_bytes(b"unified")
    path = tmp_path / MODEL_FILENAME
    path.symlink_to(target)
    with pytest.raises(ValueError, match="containing .unified. is refused"):
        require_model_file(str(path))


@pytest.mark.parametrize(
    "value",
    [
        "Model/ppe_unified_best.pt",
        "Model/unified/ppe.pt",
        "ppe_unified_best.pt",
        "/opt/weights/PPE_UNIFIED.pt",
    ],
)
def test_unified_references_are_rejected_before_any_filesystem_access(value):
    with pytest.raises(ValueError, match="containing .unified. is refused") as error:
        validate_model_path(value)
    assert str(error.value) == MODEL_POLICY_STATEMENT


def test_only_a_checkpoint_suffix_is_accepted(tmp_path):
    # Any local .pt or .onnx may be the approved weight; anything else is refused.
    assert validate_model_path(str(tmp_path / "PPE.PT")).name == "PPE.PT"
    assert validate_model_path(str(tmp_path / "best_int8.ONNX")).name == "best_int8.ONNX"
    with pytest.raises(ValueError, match="checkpoint"):
        validate_model_path(str(tmp_path / "ppe.pt.txt"))


def test_the_checkpoint_carries_the_hash_of_the_actual_file(tmp_path):
    path = tmp_path / MODEL_FILENAME
    path.write_bytes(b"approved-artifact-fixture")

    checkpoint = require_model_file(str(path))

    assert checkpoint.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert checkpoint.size_bytes == path.stat().st_size
    assert checkpoint.filename == MODEL_FILENAME


def test_recommended_pin_constant_is_the_published_value():
    """A published value only: nothing in app/ reads it, PPE_MODEL_SHA256 is enforced."""
    from app.core.model_policy import RECOMMENDED_MODEL_SHA256

    assert (
        RECOMMENDED_MODEL_SHA256
        == "ac162a4c1b1e5c94ab57578f9e5b30ca9d91862702ee8fbd225be152706a81c9"
    )


def test_pin_match_accepts_the_approved_artifact(tmp_path, monkeypatch):
    payload = b"approved-ppe-artifact"
    path = tmp_path / MODEL_FILENAME
    path.write_bytes(payload)
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", hashlib.sha256(payload).hexdigest())
    checkpoint = require_model_file()
    assert checkpoint.path == path.resolve()
    assert checkpoint.sha256 == hashlib.sha256(payload).hexdigest()
    assert checkpoint.size_bytes == len(payload)


def test_pin_mismatch_never_imports_inference_runtime(tmp_path, monkeypatch):
    path = tmp_path / MODEL_FILENAME
    path.write_bytes(b"fixture")
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "0" * 64)
    with pytest.raises(RuntimeError, match="SHA-256"):
        PPEDetector()


@pytest.mark.parametrize("extra", ["Out of scope", "worker"])
def test_checkpoint_class_mapping_stays_industrial_when_extra_names_are_ignored(extra):
    mapping = validate_class_names(list(CANONICAL_CLASS_NAMES) + [extra])
    assert set(mapping.values()) == set(CANONICAL_CLASS_NAMES)
    assert len(mapping) == len(CANONICAL_CLASS_NAMES)
    assert len(CANONICAL_CLASS_NAMES) not in mapping


@pytest.mark.parametrize("missing", ["Person", "Hardhat", "NO-Hardhat", "Safety Vest"])
def test_checkpoint_requires_each_class_in_the_current_main_minimum(missing):
    with pytest.raises(RuntimeError, match="missing required classes"):
        validate_class_names([name for name in CANONICAL_CLASS_NAMES if name != missing])


def test_current_checkpoint_minimum_does_not_invent_absent_violation_classes():
    mapping = validate_class_names(["person", "helmet", "no_helmet", "vest"])
    assert set(mapping.values()) == {"Person", "Hardhat", "NO-Hardhat", "Safety Vest"}
    assert "NO-Safety Vest" not in mapping.values()


def test_class_aliases_are_normalized_without_id_assumptions():
    names = {
        4: "worker",
        12: "helmet",
        2: "no_helmet",
        9: "vest",
        0: "no_vest",
        8: "Boot",
        7: "NO-Boot",
    }
    canonical = validate_class_names(names)
    assert canonical[8] == "Safety Boots"
    assert canonical[7] == "NO-Boot"
    assert canonical[4] == "Person"


@pytest.fixture
def mock_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / MODEL_FILENAME
    path.write_bytes(b"mocked-loader-fixture-not-deployment-weights")
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "")
    model = MagicMock()
    model.task = "detect"
    model.names = dict(enumerate(CANONICAL_CLASS_NAMES))
    model.return_value = [SimpleNamespace(boxes=[])]
    factory = MagicMock(return_value=model)
    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=factory))
    return path, model, factory


def test_one_loader_uses_only_the_approved_file_and_default_confidence(mock_checkpoint):
    path, model, factory = mock_checkpoint
    detector = PPEDetector()
    assert detector.detect(np.zeros((64, 64, 3), dtype=np.uint8)) == []
    factory.assert_called_once_with(str(path), task="detect")
    assert model.call_args.kwargs["conf"] == 0.50
    assert set(detector.class_names.values()) == set(CANONICAL_CLASS_NAMES)


def test_corrupt_checkpoint_has_actionable_error(mock_checkpoint):
    _, _, factory = mock_checkpoint
    factory.side_effect = OSError("truncated")
    with pytest.raises(RuntimeError, match="ppe.pt"):
        PPEDetector()


def test_ignored_and_duplicate_checkpoint_ids_never_escape_inference(mock_checkpoint):
    _, model, _ = mock_checkpoint
    model.names = dict(enumerate([*CANONICAL_CLASS_NAMES, "Out of scope", "worker"]))

    def box(class_id):
        return SimpleNamespace(cls=[class_id], conf=[0.99], xyxy=[[0, 0, 20, 20]])

    person_id = list(CANONICAL_CLASS_NAMES).index("Person")
    model.return_value = [
        SimpleNamespace(
            boxes=[
                box(len(CANONICAL_CLASS_NAMES)),
                box(len(CANONICAL_CLASS_NAMES) + 1),
                box(person_id),
            ]
        )
    ]
    result = PPEDetector().detect(np.zeros((64, 64, 3), dtype=np.uint8))
    assert len(result) == 1 and result[0].class_name == "Person"


def test_the_product_vocabulary_is_the_thirteen_ppe_classes():
    from app.core.ppe import EXPECTED_MODEL_CLASSES, IGNORED_MODEL_CLASSES, PRODUCT_MODEL_CLASSES

    assert PRODUCT_MODEL_CLASSES == EXPECTED_MODEL_CLASSES
    assert EXPECTED_MODEL_CLASSES == (
        "Hardhat",
        "NO-Hardhat",
        "Safety Vest",
        "NO-Safety Vest",
        "Mask",
        "NO-Mask",
        "Person",
        "Gloves",
        "NO-Gloves",
        "Safety Boots",
        "NO-Safety Boots",
        "Goggles",
        "NO-Goggles",
    )
    assert len(EXPECTED_MODEL_CLASSES) == 13
    assert set(IGNORED_MODEL_CLASSES) == {"Mask", "NO-Mask"}
    for absent in ("Ladder", "Cone", "Excavator"):
        assert absent not in EXPECTED_MODEL_CLASSES


def test_the_shipped_checkpoint_maps_by_name_and_states_the_rules_it_cannot_raise():
    """The shipped 25-class export, read as the product reads it.

    October's ids are not the product's (Person is 8, not 6), so the only thing that makes
    this checkpoint usable is that mapping is by name. Three industrial rules have no
    negative class in it at all, and the capability report is what says so instead of a
    zero on a dashboard being read as "no violations".
    """
    from app.core.ppe import SHIPPED_MODEL_CLASSES, capability_report

    report = capability_report(list(SHIPPED_MODEL_CLASSES))

    assert len(SHIPPED_MODEL_CLASSES) == 25
    assert report["checkpoint_class_count"] == 25
    assert report["undeclared_classes"] == []
    assert report["mapped_classes"]["Person"] == "Person"
    assert report["mapped_classes"]["NO-Safety Vest"] == "NO-Safety Vest"
    assert report["mapped_classes"]["Gloves"] == "Gloves"
    # Plant and vehicle classes are dropped with a stated reason, never by index.
    assert "Excavator" in report["dropped_classes"]
    assert "wheel loader" in report["dropped_classes"]
    assert "Mask" in report["dropped_classes"]
    assert report["rules_that_cannot_alert"] == ["gloves", "boots", "goggles"]
    assert report["rules"]["helmet"]["can_alert"] is True
    assert report["rules"]["vest"]["can_alert"] is True
    assert report["rules"]["boots"]["can_display"] is False
    assert "NO-Goggles" in report["missing_product_classes"]
    assert "NO-Boot" in report["missing_product_classes"]
    assert "NO-Gloves" in report["missing_product_classes"]
    # The shipped export still carries the four classes startup requires.
    assert {"Person", "Hardhat", "NO-Hardhat", "Safety Vest"} <= set(
        report["mapped_classes"].values()
    )


def test_a_product_complete_checkpoint_has_no_rule_it_cannot_raise():
    from app.core.ppe import PRODUCT_MODEL_CLASSES, capability_report

    report = capability_report(list(PRODUCT_MODEL_CLASSES))

    assert report["rules_that_cannot_alert"] == []
    assert report["missing_product_classes"] == []
    assert report["undeclared_classes"] == []


def test_an_undeclared_class_is_reported_rather_than_dropped_quietly():
    """A renamed PPE class must surface, not vanish behind a log line."""
    from app.core.ppe import capability_report

    report = capability_report(["Person", "Hardhat", "NO-Hardhat", "Safety Vest", "Hard-Hat-No"])

    assert report["undeclared_classes"] == ["Hard-Hat-No"]
    assert "Hard-Hat-No" not in report["dropped_classes"]


def test_the_report_says_nothing_when_no_checkpoint_is_loaded():
    from app.core.ppe import capability_report

    report = capability_report(None)

    assert report["capabilities_known"] is False
    assert report["rules_that_cannot_alert"] == []
    assert report["checkpoint_class_count"] is None


def test_the_real_loader_keeps_the_emitted_names_for_the_capability_report(tmp_path, monkeypatch):
    """The report must see what the export emits, not the six canonical names.

    `PPEDetector.class_names` is the canonical map the loader serves. Reading the report
    from it made `dropped` and `undeclared` empty for the shipped 25-class checkpoint, which
    turned the undeclared safety net into dead code and made three documents describe a
    mapping the API never returned. This drives the real constructor.
    """
    from app.core.detector import detection_availability
    from app.core.model_status import capability_report
    from app.core.ppe import SHIPPED_MODEL_CLASSES

    # This test is about the report, not about what an earlier test left in the cache: with a
    # primed cache it passed without ever reaching the availability check, which is why it was
    # green in the suite and a ValueError in a fresh interpreter.
    detection_availability.cache_clear()

    path = tmp_path / MODEL_FILENAME
    path.write_bytes(b"shipped-vocabulary-fixture")
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "")
    model = MagicMock()
    model.task = "detect"
    model.names = dict(enumerate(SHIPPED_MODEL_CLASSES))
    model.return_value = [SimpleNamespace(boxes=[])]
    monkeypatch.setitem(
        sys.modules, "ultralytics", SimpleNamespace(YOLO=MagicMock(return_value=model))
    )

    detector = PPEDetector()

    # The canonical map the rest of the product uses stays canonical.
    assert len(detector.class_names) == 6
    # The emitted names are kept, and the report is built from them.
    assert detector.checkpoint_class_names is not None
    assert len(detector.checkpoint_class_names) == 25

    report = capability_report(detector)

    assert report["capabilities_known"] is True
    assert len(report["checkpoint_classes"]) == 25
    assert "Excavator" in report["dropped_checkpoint_classes"]
    assert report["undeclared_checkpoint_classes"] == []
    assert report["rules_that_cannot_alert"] == ["gloves", "boots", "goggles"]
    assert report["supported_negative_rules"] == ["helmet", "vest"]


def test_full_ppe_checkpoint_loads_and_only_mask_is_ignored():
    from app.core.ppe import EXPECTED_MODEL_CLASSES

    canonical = validate_class_names(list(EXPECTED_MODEL_CLASSES))
    loaded = set(canonical.values())
    assert "Mask" not in loaded and "NO-Mask" not in loaded
    assert loaded == {
        "Person",
        "Hardhat",
        "NO-Hardhat",
        "Safety Vest",
        "NO-Safety Vest",
        "Gloves",
        "NO-Gloves",
        "Safety Boots",
        "NO-Boot",
        "Goggles",
        "NO-Goggles",
    }
    assert canonical[EXPECTED_MODEL_CLASSES.index("NO-Safety Boots")] == "NO-Boot"


def test_checkpoint_without_mask_still_starts(mock_checkpoint):
    _, model, _ = mock_checkpoint
    from app.core.ppe import EXPECTED_MODEL_CLASSES

    model.names = dict(
        enumerate([name for name in EXPECTED_MODEL_CLASSES if name not in {"Mask", "NO-Mask"}])
    )
    detector = PPEDetector()
    assert "Mask" not in detector.class_names.values()
    assert detector.supported_negative_rules == frozenset(
        {"helmet", "vest", "gloves", "boots", "goggles"}
    )


def test_fingerprint_names_the_file_that_was_actually_loaded(tmp_path):
    """The startup log must name the real checkpoint, not the historical default.

    An operator doing a model swap reads that line to confirm which file is live. When
    the fingerprint reported the MODEL_FILENAME constant it said "ppe.pt" while the
    process was running best_int8.onnx, which is exactly the kind of label that makes a
    swap impossible to verify from the logs.
    """
    checkpoint = tmp_path / "best_int8.onnx"
    checkpoint.write_bytes(b"int8-export-fixture")

    loaded = require_model_file(str(checkpoint))

    assert loaded.filename == "best_int8.onnx"
    assert loaded.size_bytes == checkpoint.stat().st_size
