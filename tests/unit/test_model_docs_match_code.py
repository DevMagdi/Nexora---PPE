"""The documents must describe the code, not a policy the code stopped enforcing.

The repository claimed `ppe.pt` was the only accepted filename while
`app/core/model_policy.py` accepted any local `.pt` or `.onnx`, and it described the
int8 ONNX path without naming its dependency or its class map. These assertions are
cheap and they fail the moment a document drifts back to the old claim.
"""

from __future__ import annotations

from pathlib import Path

from app.core.model_policy import ALLOWED_SUFFIXES, MODEL_FILENAME, MODEL_POLICY_STATEMENT

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")
MODEL_README = (ROOT / "Model" / "README.md").read_text(encoding="utf-8")
POLICY = (ROOT / "docs" / "PPE_WEIGHT_POLICY.md").read_text(encoding="utf-8")


def test_every_accepted_suffix_is_documented():
    assert set(ALLOWED_SUFFIXES) == {".pt", ".onnx"}
    for suffix in ALLOWED_SUFFIXES:
        assert suffix in MODEL_README
        assert suffix in README


def test_the_docs_no_longer_call_ppe_pt_the_only_accepted_name():
    assert "the only checkpoint the application accepts" not in MODEL_README
    assert "هذا هو الاسم الوحيد المقبول" not in README
    assert "`ppe.pt` فقط" not in POLICY


def test_the_onnx_option_names_its_dependency_and_its_class_map():
    for document in (MODEL_README, README, POLICY):
        assert "PPE_ONNX_CLASSES" in document
    assert "requirements/onnx.txt" in MODEL_README
    assert (ROOT / "requirements" / "onnx.txt").is_file()
    assert "onnxruntime" in (ROOT / "requirements" / "onnx.txt").read_text(encoding="utf-8")


def test_the_install_and_pin_procedure_is_written_down():
    assert "sha256sum" in MODEL_README
    assert "PPE_MODEL_SHA256" in MODEL_README
    # The default filename is still worth documenting, even though it is only a default.
    assert MODEL_FILENAME in MODEL_README


def test_the_api_field_that_proves_which_weights_are_live_is_documented():
    for document in (MODEL_README, README, POLICY):
        assert "model_identity" in document
    assert "/meta/system" in MODEL_README


def test_one_policy_sentence_is_quoted_everywhere():
    """Code and documents say the same thing, word for word, about accepted weights."""
    for document in (README, MODEL_README, POLICY):
        assert MODEL_POLICY_STATEMENT in document


def test_the_shipped_env_does_not_pin_a_checkpoint_by_default():
    """A pin that ships set refuses the next deliberate swap at startup."""
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    lines = [
        line.strip()
        for line in env_example.splitlines()
        if line.strip().startswith("PPE_MODEL_SHA256")
    ]
    assert lines == ["PPE_MODEL_SHA256="]


def test_the_throughput_artifact_records_hardware_and_camera_counts():
    throughput = (ROOT / "docs" / "THROUGHPUT.md").read_text(encoding="utf-8")
    assert "frames per second" in throughput.lower()
    for cameras in ("| 1 |", "| 2 |", "| 4 |"):
        assert cameras in throughput
    assert "1280x720" in throughput
    assert "1 logical CPU" in throughput or "1 vCPU" in throughput
    assert "scripts/benchmark_inference.py" in throughput
    for artifact in ("throughput_fp32.json", "throughput_int8.json"):
        assert (ROOT / "docs" / "benchmarks" / artifact).is_file()


def test_no_document_still_states_the_old_filename_rule():
    """Every document that named ppe.pt as the only file has been corrected."""
    stale = [
        "اسم ملف مقبول واحد",
        "الملف المقبول الوحيد",
        "the only accepted file",
        "one accepted filename",
        "بنفس اسم الملف",
    ]
    for path in (ROOT / "docs").rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for phrase in stale:
            assert phrase not in text, f"{path.relative_to(ROOT)} still says {phrase!r}"


def test_no_document_names_the_constant_that_is_not_read_at_runtime():
    """Scan every document, with exactly one named exception.

    docs/ACCURACY.md cites the historical name and belongs to the accuracy workstream;
    the module keeps that name as an alias so the citation stays true. Everything else,
    including any document added later, must name RECOMMENDED_MODEL_SHA256.
    """
    documents = [
        *(ROOT / "docs").rglob("*.md"),
        ROOT / "README.md",
        ROOT / "Model" / "README.md",
    ]
    for path in documents:
        if path.name == "ACCURACY.md":
            continue
        assert "APPROVED_MODEL_SHA256" not in path.read_text(encoding="utf-8"), path

    from app.core.model_policy import APPROVED_MODEL_SHA256, RECOMMENDED_MODEL_SHA256

    assert APPROVED_MODEL_SHA256 == RECOMMENDED_MODEL_SHA256
