"""Swapping the weights must be one step: a new file plus one config line.

A newly trained export arrives as `best.pt`, so the path may point at any local `.pt`
checkpoint, and a checkpoint that names its classes differently is mapped through
`PPE_MODEL_CLASS_MAP` instead of a code change. The old rules that protect against a
substituted model stay: remote URLs and the historical "unified" names are still refused.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings, settings
from app.core.detector import PPEDetector
from app.core.model_policy import validate_model_path
from app.core.ppe import canonical_class_name


def test_a_newly_trained_export_can_be_pointed_at_without_renaming(tmp_path):
    weight = tmp_path / "best.pt"
    weight.write_bytes(b"checkpoint placeholder")

    assert validate_model_path(str(weight)) == weight.resolve()


def test_remote_and_unified_references_are_still_refused():
    with pytest.raises(ValueError, match="remote checkpoints are not permitted"):
        validate_model_path("https://example.com/best.pt")
    with pytest.raises(ValueError, match="unified"):
        validate_model_path("Model/ppe_unified_best.pt")


def test_a_non_checkpoint_file_is_refused(tmp_path):
    with pytest.raises(ValueError, match="checkpoint"):
        validate_model_path(str(tmp_path / "weights.txt"))


def test_an_onnx_export_is_accepted_so_the_swap_can_be_a_config_choice(tmp_path):
    assert validate_model_path(str(tmp_path / "best_int8.onnx")).name == "best_int8.onnx"


def test_the_path_comes_from_config():
    assert Settings(_env_file=None).PPE_MODEL_PATH == "Model/ppe.pt"
    assert (
        Settings(_env_file=None, PPE_MODEL_PATH="Model/best.pt").PPE_MODEL_PATH == "Model/best.pt"
    )


def test_a_checkpoint_class_map_is_read_from_config():
    configured = Settings(
        _env_file=None,
        PPE_MODEL_CLASS_MAP="hardhat:Hardhat, no_helmet:NO-Hardhat,safety vest:Safety Vest",
    )

    mapping = configured.model_class_map

    assert mapping["hardhat"] == "Hardhat"
    assert mapping["no helmet"] == "NO-Hardhat"  # separators are normalised
    assert mapping["safety vest"] == "Safety Vest"


def test_an_unknown_product_class_in_the_map_is_refused_at_startup():
    with pytest.raises(ValueError, match="unknown product class"):
        Settings(_env_file=None, PPE_MODEL_CLASS_MAP="helmet:HardHatTypo")


def test_a_malformed_map_entry_is_refused():
    with pytest.raises(ValueError, match="must look like"):
        Settings(_env_file=None, PPE_MODEL_CLASS_MAP="helmet")


def test_a_differently_named_checkpoint_is_mapped_onto_the_product_vocabulary(monkeypatch):
    monkeypatch.setattr(
        settings, "PPE_MODEL_CLASS_MAP", "head_helmet:Hardhat,no_head_helmet:NO-Hardhat"
    )

    mapped = PPEDetector._mapped_class_names(
        {0: "head_helmet", 1: "no_head_helmet", 2: "Person", 3: "forklift"}
    )

    assert mapped[0] == "Hardhat"
    assert mapped[1] == "NO-Hardhat"
    assert mapped[2] == "Person"
    assert mapped[3] == "forklift"  # unmapped names keep the built-in alias handling
    assert canonical_class_name(mapped[0]) == "Hardhat"


def test_without_a_map_the_checkpoint_names_are_used_as_they_are(monkeypatch):
    monkeypatch.setattr(settings, "PPE_MODEL_CLASS_MAP", "")

    mapped = PPEDetector._mapped_class_names({0: "helmet", 1: "Person"})

    assert mapped == {0: "helmet", 1: "Person"}
    assert canonical_class_name(mapped[0]) == "Hardhat"  # built-in alias still applies
