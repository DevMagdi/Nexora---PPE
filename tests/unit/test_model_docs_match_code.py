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


# A sentence that talks about the checkpoint filename must also carry the permission:
# that the name is a default, that any local file is allowed, or that it is not a gate.
# The test is structural rather than a list of phrasings, because a list only catches the
# sentences that were already removed. Arabic is matched with its diacritics stripped, so
# a verb written with or without them is the same verb.
_ARABIC_MARKS = re.compile(r"[\u064b-\u0652\u0670\u0640]")
# The checkpoint by name, or the "filename" the claim is really about: a sentence can
# make the name the gate without repeating the literal file ("the file name is checked
# before and after resolve()").
_FILENAME_MENTION = re.compile(r"(ppe\.pt|file\s*name|filename|اسم\s+الملف)", re.IGNORECASE)
# Anything that makes the sentence about whether that name is accepted or required.
_GATE_WORDING = re.compile(
    r"("
    r"accept|allow|refus|reject|check|requir|must|only|sole"
    r"|يقبل|قبول|مقبول|يرفض|رفض|مرفوض|يفحص|فحص|يتحقق|تحقق|يتطلب|يطلب|يجب|فقط|وحيد|الوحيد|إلا"
    r")",
    re.IGNORECASE,
)
# The permission itself: the name is a default, or any local checkpoint is allowed.
_PERMISSION_WORDING = re.compile(
    r"(default|any\s+local|افتراضي|أي\s+ملف\s+محلي|اي\s+ملف\s+محلي)", re.IGNORECASE
)
# A denial. Arabic "لا" alone is deliberately absent: "لا يقبل ... إلا ppe.pt" asserts
# exclusivity, it does not deny it, so exclusivity is gate wording. "غير" is both words:
# a denial when it sits on an adjective ("غير مطلوب" = not required, "غير صناعية" =
# non-industrial) and a comparator when it introduces the checkpoint ("غير ppe.pt" =
# anything other than ppe.pt), which asserts the gate rather than denying it. The
# comparator reading is removed before the clause is tested, so a refusal that names the
# file as the thing excluded is still a refusal.
_NEGATION = re.compile(
    r"(\bnot\b|n't\b|\bnever\b|\bno longer\b|غير|ليس|بدون|لا\s+يوجد)", re.IGNORECASE
)
_COMPARATOR = re.compile(r"غير\s+(?:ال)?(?:model/)?ppe\.pt", re.IGNORECASE)


def _denied(clause: str) -> bool:
    return bool(_NEGATION.search(_COMPARATOR.sub(" ", clause)))


# An assertion of name equality carries no verb ("an absolute path with the same
# filename"), so the structural rule cannot see it; this is the one shape it needs help
# with, and it is named as such rather than hidden in a list of sentences.
_NAME_EQUALITY = re.compile(r"(same\s+(?:file\s*)?name|بنفس\s+اسم\s+الملف)", re.IGNORECASE)


MODEL_POLICY_DOCS = (
    ROOT / "README.md",
    ROOT / "Model" / "README.md",
    ROOT / "docs" / "PPE_WEIGHT_POLICY.md",
    ROOT / "docs" / "INDUSTRIAL_GUIDE_AR.md",
    ROOT / "docs" / "VALIDATION_REPORT.md",
    ROOT / "docs" / "CHANGE_MANIFEST.md",
    ROOT / "docs" / "THROUGHPUT.md",
)


def _strip_arabic_marks(text: str) -> str:
    return _ARABIC_MARKS.sub("", text)


def _sentences(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", _strip_arabic_marks(text))
    # A sentence ends at . ! ? even when a closing quote or backtick follows it; otherwise
    # one sentence swallows the next and a later "not" can hide an earlier claim.
    return [part for part in re.split(r"(?<=[.!?])[`\"']?\s+", flat) if part.strip()]


def _clause(sentence: str, position: int) -> str:
    separators = (". ", "; ", ": ", ", ", "، ", " | ")
    boundaries = [sentence.rfind(sep, 0, position) for sep in separators]
    start = max(boundaries) + 1 if max(boundaries) >= 0 else 0
    ends = [found for found in (sentence.find(sep, position) for sep in separators) if found != -1]
    return sentence[start : min(ends) if ends else len(sentence)]


def _undoubted_gate_words(sentence: str) -> list[re.Match[str]]:
    """Gate wording that is not itself denied ("there is no warning-only mode")."""
    return [
        match
        for match in _GATE_WORDING.finditer(sentence)
        if not _denied(_clause(sentence, match.start()))
    ]


def _filename_gate_claims(text: str) -> list[str]:
    """Sentences that make the filename a gate without saying it is a default."""
    findings: list[str] = []
    for sentence in _sentences(text):
        if _NAME_EQUALITY.search(sentence):
            findings.append(sentence.strip()[:200])
            continue
        if not _undoubted_gate_words(sentence):
            continue
        # The permission covers the whole sentence: a table row states the default in one
        # cell and the name in another. The denial is read from the claim's own clause, so a
        # "not" about something else in a long sentence cannot hide the claim.
        if _PERMISSION_WORDING.search(sentence):
            continue
        for mention in _FILENAME_MENTION.finditer(sentence):
            if _denied(_clause(sentence, mention.start())):
                continue
            findings.append(sentence.strip()[:200])
            break
    return findings


def test_no_document_claims_the_filename_is_the_gate():
    """A mention of the checkpoint name without the permission wording is a finding."""
    for path in MODEL_POLICY_DOCS:
        claims = _filename_gate_claims(path.read_text(encoding="utf-8"))
        assert claims == [], f"{path.relative_to(ROOT)} claims the filename is the gate: {claims}"


def test_the_claim_detector_reads_the_claim_and_not_the_phrasing():
    """The detector is tested with wordings this branch never wrote."""
    old = (
        "Install the approved `ppe.pt` artifact in this directory (`Model/ppe.pt`). It is the "
        "only checkpoint the application accepts: the file name is checked before and after "
        "`resolve()`, and any unified name aborts startup."
    )
    assert _filename_gate_claims(old)

    claims = [
        "Only Model/ppe.pt is accepted.",
        "The application accepts exactly one filename, and it is ppe.pt.",
        "| Accepted weights | ppe.pt |",
        "Weights are accepted only as ppe.pt.",
        "ppe.pt is the required filename.",
        "The model file must be ppe.pt.",
        "No other filename is allowed.",
        "Only ppe.pt is allowed.",
        "The file name is checked before and after resolve().",
        "The checkpoint must be named ppe.pt.",
        "هذا هو الاسم الوحيد المقبول: ppe.pt",
        "لا يقبل التطبيق إلا ppe.pt.",
        "يُرفض أي ملف لا يكون اسمه ppe.pt.",
        "يجب أن يكون اسمه ppe.pt.",
        "الملف المقبول الوحيد ppe.pt.",
        "ضع الملف في Model/ppe.pt أو مساراً مطلقاً بنفس اسم الملف.",
        "يُرفض أي ملف غير ppe.pt.",
        "The weights file is rejected unless it is ppe.pt.",
        "Only the file named ppe.pt is loaded.",
    ]
    for claim in claims:
        assert _filename_gate_claims(claim), claim

    # And the sentences this work wrote, including the ones that mention the default, are
    # not findings.
    allowed = [
        "`Model/ppe.pt` is only the default value of `PPE_MODEL_PATH`, not the only accepted name.",
        "The filename itself is not a gate: a newly trained export can stay `best.pt`.",
        "| ملفات الوزن المقبولة | أي ملف محلي ينتهي بـ `.pt` أو `.onnx`؛ الافتراضي `Model/ppe.pt` |",
        "أما اسم الملف نفسه فليس بوابة، و`ppe.pt` هو الافتراضي فقط.",
        "cp /media/approved/ppe.pt Model/ppe.pt",
    ]
    for sentence in allowed:
        assert _filename_gate_claims(sentence) == [], sentence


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
