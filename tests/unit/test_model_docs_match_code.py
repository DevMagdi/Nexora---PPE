"""The documents must describe the code, not a policy the code stopped enforcing.

The repository claimed `ppe.pt` was the only accepted filename while
`app/core/model_policy.py` accepted any local `.pt` or `.onnx`, and it described the
int8 ONNX path without naming its dependency or its class map. These assertions are
cheap and they fail the moment a document drifts back to the old claim.
"""

from __future__ import annotations

import re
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


# A claim that the filename is the gate, in any wording. Literal phrase lists were the
# hole here: they caught the sentences that had been removed and nothing that said the
# same thing differently, which is how "the file name is checked before and after
# resolve()" could have sat in Model/README.md while this file passed.
_FILENAME_GATE_CLAIM = re.compile(
    r"("
    r"only\s+(?:the\s+)?(?:accepted|checkpoint|file|filename|file\s*name|name)\b"
    r"|sole\s+(?:accepted\s+)?(?:checkpoint|file)\b"
    r"|(?:file\s*name|filename|name)\s+(?:is|must\s+be|has\s+to\s+be)\s+checked"
    r"|checked\s+(?:before|after)\s+and\s+(?:before|after)"
    r"|must\s+be\s+(?:named\s+|called\s+)?`?ppe\.pt"
    r"|has\s+to\s+be\s+(?:named\s+)?`?ppe\.pt"
    r"|\bthe\s+only\s+name\s+accepted\b"
    r"|only\s+[\w`./-]+(?:\s+[\w`./-]+){0,3}\s+is\s+accepted"
    r"|الاسم\s+الوحيد\s+المقبول"
    r"|اسم\s+الملف\s+المقبول"
    r"|الملف\s+المقبول\s+الوحيد"
    r"|بنفس\s+اسم\s+الملف"
    r"|يجب\s+أن\s+يكون\s+اسمه"
    r"|لا\s+يُقبل\s+إلا"
    r")",
    re.IGNORECASE,
)

# A sentence that denies the claim ("not the only accepted name", "no longer") is the
# document doing the right thing, so it is not a finding.
_NEGATION = re.compile(r"(\bnot\b|n't\b|\bnever\b|\bno longer\b|غير|ليس|بدون|لا\s)", re.IGNORECASE)

MODEL_POLICY_DOCS = (
    ROOT / "README.md",
    ROOT / "Model" / "README.md",
    ROOT / "docs" / "PPE_WEIGHT_POLICY.md",
    ROOT / "docs" / "INDUSTRIAL_GUIDE_AR.md",
    ROOT / "docs" / "VALIDATION_REPORT.md",
    ROOT / "docs" / "CHANGE_MANIFEST.md",
    ROOT / "docs" / "THROUGHPUT.md",
)


def _sentences(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", text)
    # A sentence ends at . ! ? even when a closing quote or backtick follows it; otherwise
    # one sentence swallows the next and a later "not" can hide an earlier claim.
    return [part for part in re.split(r"(?<=[.!?])[`\"']?\s+", flat) if part.strip()]


def _denied(sentence: str, match: re.Match[str]) -> bool:
    """True when the clause the claim sits in denies it ("not the only accepted name").

    Only the text between the previous clause boundary and the claim counts: a "not"
    later in the sentence is about something else.
    """
    boundaries = [sentence.rfind(sep, 0, match.start()) for sep in (". ", "; ", ": ", ", ")]
    start = max(boundaries) + 1 if max(boundaries) >= 0 else 0
    return bool(_NEGATION.search(sentence[start : match.start()]))


def _filename_gate_claims(text: str) -> list[str]:
    findings: list[str] = []
    for sentence in _sentences(text):
        for match in _FILENAME_GATE_CLAIM.finditer(sentence):
            if not _denied(sentence, match):
                findings.append(sentence.strip()[:200])
                break
    return findings


def test_no_document_claims_the_filename_is_the_gate():
    """Any wording of the old rule fails, not only the five sentences that were removed."""
    for path in MODEL_POLICY_DOCS:
        claims = _filename_gate_claims(path.read_text(encoding="utf-8"))
        assert claims == [], (
            f"{path.relative_to(ROOT)} still claims the filename is the gate: {claims}"
        )


def test_the_claim_detector_recognises_the_old_sentence_and_its_variants():
    """The detector itself is tested: a guard that cannot see the claim proves nothing."""
    old = (
        "Install the approved `ppe.pt` artifact in this directory (`Model/ppe.pt`). It is the "
        "only checkpoint the application accepts: the file name is checked before and after "
        "`resolve()`, and any unified name aborts startup."
    )
    assert _filename_gate_claims(old)

    variants = [
        "Only Model/ppe.pt is accepted.",
        "The file name is checked before and after resolve().",
        "The checkpoint must be named ppe.pt.",
        "هذا هو الاسم الوحيد المقبول.",
        "ضع الملف في Model/ppe.pt أو مساراً مطلقاً بنفس اسم الملف.",
        "يجب أن يكون اسمه ppe.pt.",
    ]
    for variant in variants:
        assert _filename_gate_claims(variant), variant

    # And the sentences this work wrote are not findings.
    for allowed in (
        "`Model/ppe.pt` is only the default value of `PPE_MODEL_PATH`, not the only accepted name.",
        "The filename itself is not a gate: a newly trained export can stay `best.pt`.",
        "أما اسم الملف نفسه فليس بوابة، و`ppe.pt` هو الافتراضي فقط.",
    ):
        assert _filename_gate_claims(allowed) == [], allowed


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
