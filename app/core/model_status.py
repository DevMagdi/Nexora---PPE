"""What the running process knows about the checkpoint it serves.

The routes ask this module instead of importing `MODEL_FILENAME`: a route that answers a
question about runtime state from a compile-time constant is exactly how `/meta/system`
kept reporting `ppe.pt` while an ONNX export was loaded. Everything here reads the
detector, and a detector that cannot answer (a test double, or a process that never
built one) is reported as such instead of being guessed at.
"""

from __future__ import annotations

import copy
from typing import Any

from app.core.config import settings
from app.core.ppe import PPE_CLASSES, canonical_class_name, ppe_meta, supported_negative_rules


def identity(detector: Any) -> dict:
    """Which weights are loaded: filename, hash, size, backend, class map and the pin.

    A real detector answers with its own fingerprint. Anything else is reported as the
    configured checkpoint with ``loaded: false`` and no hash, so the endpoint never
    claims a fingerprint it does not have.
    """
    reported = getattr(detector, "model_identity", None)
    if isinstance(reported, dict):
        # A copy: a caller that edited the response must not rewrite what the detector
        # reports about itself.
        return copy.deepcopy(reported)
    pin = settings.PPE_MODEL_SHA256.strip().lower()
    # `filename` stays null when nothing is loaded: the same field must not mean "loaded
    # from this file" in one case and "configured to use this file" in the other. The
    # configured path has its own field.
    return {
        "loaded": False,
        "filename": None,
        "configured_path": str(settings.PPE_MODEL_PATH),
        "path": None,
        "sha256": None,
        "size_bytes": None,
        "backend": None,
        "classes": {},
        "pin": {
            "configured": bool(pin),
            "sha256": pin or None,
            "enforced": bool(pin),
            "matched": None,
        },
    }


def class_names(detector: Any) -> dict[int, str] | list[str] | None:
    names = getattr(detector, "class_names", None)
    return names if isinstance(names, dict | list) else None


def capability_report(detector: Any) -> dict:
    """The product vocabulary, plus what this checkpoint can actually do.

    ``checkpoint_classes`` is the loaded id-to-name map: without it an operator can see
    which rules exist but not which class ids the running export emits.
    """
    result = ppe_meta()
    names = class_names(detector)
    known = names is not None
    supported = supported_negative_rules(names) if known else None
    canonical = (
        {
            canonical_class_name(name)
            for name in (names.values() if isinstance(names, dict) else names)
        }
        if known
        else set()
    )
    result["capabilities_known"] = known
    result["supported_negative_rules"] = (
        [key for key in PPE_CLASSES if key in supported] if supported is not None else None
    )
    result["checkpoint_classes"] = (
        {str(class_id): name for class_id, name in sorted(names.items())} if known else {}
    )
    result["checkpoint_filename"] = identity(detector)["filename"]
    for rule in result["items"]:
        pair = PPE_CLASSES[rule["key"]]
        rule["negative_supported"] = rule["key"] in supported if known else None
        rule["positive_supported"] = pair["positive"] in canonical if known else None
    return result
