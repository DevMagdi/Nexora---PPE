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
from app.core.detector import detection_availability
from app.core.ppe import (
    PPE_CLASSES,
    ppe_meta,
    supported_negative_rules,
)
from app.core.ppe import capability_report as checkpoint_capability_report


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
    """The checkpoint's own class names, before canonicalization.

    ``PPEDetector.class_names`` is the canonical map the loader serves (six entries for the
    shipped weights); the capability report needs the names the export actually emits, or
    the dropped and undeclared sets are empty and a renamed PPE class is invisible. A
    detector double that only has ``class_names`` still answers, so the fallback stays.
    """
    raw = getattr(detector, "checkpoint_class_names", None)
    if isinstance(raw, dict | list) and raw:
        return raw
    names = getattr(detector, "class_names", None)
    return names if isinstance(names, dict | list) else None


def detection_state(detector: Any) -> dict:
    """Whether this deployment can detect at all, and the sentence when it cannot.

    One shape for every endpoint and every screen that has to say it. A loaded detector
    answers yes. A deferred one answers from ``detection_availability()``, which checks the
    checkpoint and the runtime without loading either, so asking never costs a model.
    """
    if getattr(detector, "loaded", False):
        return {"enabled": True, "reason": None}
    available, reason = detection_availability()
    return {"enabled": available, "reason": reason}


def capability_report(detector: Any) -> dict:
    """The product vocabulary, plus what this checkpoint can actually do.

    ``checkpoint_classes`` is the loaded id-to-name map: without it an operator can see
    which rules exist but not which class ids the running export emits. Everything about
    what can fire is computed from those names by ``app.core.ppe.capability_report``, so a
    swapped checkpoint cannot leave the API, the console or a document claiming a rule the
    weights cannot raise.
    """
    result = ppe_meta()
    # A deployment can run the whole console with no model runtime installed. That is a state
    # the console states in one calm sentence, not a 500 and not a blank screen, so every
    # capability report carries it: enabled, and the reason when it is not.
    result["detection"] = detection_state(detector)
    names = class_names(detector)
    known = names is not None
    supported = supported_negative_rules(names) if known else None
    report = checkpoint_capability_report(names)
    result["capabilities_known"] = known
    result["supported_negative_rules"] = (
        [key for key in PPE_CLASSES if key in supported] if supported is not None else None
    )
    result["checkpoint_classes"] = (
        {str(class_id): name for class_id, name in sorted(names.items())} if known else {}
    )
    result["checkpoint_filename"] = identity(detector)["filename"]
    # The machine-readable answer to "can this rule fire with these weights", which is what
    # an integrator, the camera form and the live counters all read instead of assuming.
    result["rules_that_cannot_alert"] = report["rules_that_cannot_alert"]
    result["rules_that_cannot_display"] = report["rules_that_cannot_display"]
    result["missing_product_classes"] = report["missing_product_classes"]
    result["dropped_checkpoint_classes"] = report["dropped_classes"]
    result["undeclared_checkpoint_classes"] = report["undeclared_classes"]
    for rule in result["items"]:
        pair = PPE_CLASSES[rule["key"]]
        rule["negative_supported"] = rule["key"] in supported if known else None
        rule["positive_supported"] = (
            pair["positive"] in report["mapped_classes"].values() if known else None
        )
        rule["can_alert"] = rule["key"] not in report["rules_that_cannot_alert"] if known else None
    return result


def rules_the_checkpoint_cannot_alert(detector: Any, enabled: list[str] | None) -> list[str]:
    """The enabled rules these weights can never raise, in the order they were enabled.

    Accepted, never refused: a site may keep a rule set for the checkpoint it will install
    later. Silence is what is not allowed - the save response and the screen both carry
    this list, because a rule that can never fire is indistinguishable from a rule that
    fires and finds nothing.
    """
    if not enabled:
        return []
    report = checkpoint_capability_report(class_names(detector))
    if not report["capabilities_known"]:
        return []
    blocked = set(report["rules_that_cannot_alert"])
    return [key for key in enabled if key in blocked]
