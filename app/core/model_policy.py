"""The weight policy for Mantik PPE - one sentence, enforced here.

Weights are a local checkpoint the operator installs and points ``PPE_MODEL_PATH`` at:
any ``.pt`` or ``.onnx`` file. Any path or name carrying the historical "unified"
naming is refused before the process can start. Nothing is downloaded, renamed or
substituted at runtime, and the filename is not a gate - a newly trained export arrives
as ``best.pt`` and forcing a rename taught people to copy files over the approved one.

Swapping the model is one step: drop the new file in, point ``PPE_MODEL_PATH`` at it,
and set ``PPE_MODEL_SHA256`` to that file's hash (or clear it). The pin describes the
file the operator deliberately installed; it is never inherited from the previous one.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

# The default checkpoint name. Any local .pt or .onnx is accepted; see
# MODEL_POLICY_STATEMENT for the sentence the code and every document repeat.
MODEL_FILENAME = "ppe.pt"
# .pt for the torch path, .onnx for the int8 CPU export the product ships.
ALLOWED_SUFFIXES = (".pt", ".onnx")
MODEL_DIRNAME = "Model"
DEFAULT_MODEL_PATH = f"{MODEL_DIRNAME}/{MODEL_FILENAME}"
REPO_ROOT = Path(__file__).resolve().parents[2]

# The one sentence. It is the refusal message for a unified reference and the sentence
# README.md, Model/README.md and docs/PPE_WEIGHT_POLICY.md quote, so the code and the
# documents cannot drift apart without a test failing.
MODEL_POLICY_STATEMENT = (
    "Weights must be a local .pt or .onnx checkpoint that the operator installed; "
    "any path or name containing 'unified' is refused."
)

# The recommended pin for the approved export. It is a published value, not a runtime
# input: nothing in app/ reads it. Enforcement is PPE_MODEL_SHA256 only, which is why a
# site that swaps the checkpoint has to update that variable with the new file's hash.
RECOMMENDED_MODEL_SHA256 = "15c758c669eeb557d9439bd18c5a3929680238122a95286210ca69e11af8218a"
# The historical name for the same published value, kept as an alias because
# docs/ACCURACY.md cites it and that report is owned by another workstream. It is still
# not a runtime input; do not add code that reads it.
APPROVED_MODEL_SHA256 = RECOMMENDED_MODEL_SHA256

# Any of these fragments marks a forbidden (unified) weight reference.
FORBIDDEN_MODEL_MARKERS: tuple[str, ...] = ("unified", "ppe_unified_best")


@dataclass(frozen=True)
class Checkpoint:
    """A validated local checkpoint and the hash of the bytes that will be served."""

    path: Path
    sha256: str
    size_bytes: int

    @property
    def filename(self) -> str:
        return self.path.name


def is_forbidden_model_reference(value: str | Path) -> bool:
    haystack = str(value or "").casefold()
    return any(marker in haystack for marker in FORBIDDEN_MODEL_MARKERS)


def validate_model_path(value: str) -> Path:
    """Restrict every entry point to a local checkpoint of an accepted type."""
    text = str(value or "").strip()
    if is_forbidden_model_reference(text):
        raise ValueError(MODEL_POLICY_STATEMENT)
    if not text or "://" in text:
        raise ValueError(
            f"PPE_MODEL_PATH must be a local checkpoint path ({', '.join(ALLOWED_SUFFIXES)}); "
            "downloads and remote checkpoints are not permitted"
        )
    path = Path(text)
    if path.suffix.casefold() not in ALLOWED_SUFFIXES:
        raise ValueError(
            f"PPE_MODEL_PATH must point to a checkpoint ({', '.join(ALLOWED_SUFFIXES)}), "
            f"not {path.name!r}"
        )
    if not path.is_absolute():
        path = REPO_ROOT / path
    resolved = path.resolve()
    if is_forbidden_model_reference(resolved):
        raise ValueError(MODEL_POLICY_STATEMENT)
    if resolved.suffix.casefold() not in ALLOWED_SUFFIXES:
        raise ValueError(
            f"PPE_MODEL_PATH must point to a checkpoint ({', '.join(ALLOWED_SUFFIXES)}), "
            f"not {resolved.name!r}"
        )
    return resolved


def resolve_backend(configured: str, path: str | Path) -> str:
    """Which inference runtime serves this checkpoint: ``auto``, ``torch`` or ``onnx``.

    A forced ``onnx`` on a PyTorch checkpoint is a configuration mistake, and answering
    it with "install onnxruntime" misdiagnoses it: onnxruntime cannot read a ``.pt`` at
    all. Name the real problem instead.
    """
    suffix = Path(path).suffix.casefold()
    if configured == "auto":
        return "onnx" if suffix == ".onnx" else "torch"
    if configured == "onnx" and suffix != ".onnx":
        raise ValueError(
            "PPE_MODEL_BACKEND=onnx needs an .onnx export, but "
            f"{Path(path).name} is a PyTorch checkpoint; set PPE_MODEL_BACKEND=auto to "
            "serve it with ultralytics, or install the .onnx export"
        )
    if configured not in {"torch", "onnx"}:
        raise ValueError("PPE_MODEL_BACKEND must be auto, torch or onnx")
    return configured


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()
