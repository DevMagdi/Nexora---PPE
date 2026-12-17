"""Deployment preflight: python -m app.model_check [--smoke].

The policy is one sentence (`app.core.model_policy.MODEL_POLICY_STATEMENT`): weights are
a local `.pt` or `.onnx` checkpoint the operator installed, and any path or name
containing `unified` is refused. This command prints the same identity the API reports,
so an operator can compare them before and after a swap.
"""

from __future__ import annotations

import argparse
import json
import sys

from app.alerts.channels import warn_if_no_channel
from app.core.model_policy import MODEL_POLICY_STATEMENT


def _error_message(exc: BaseException) -> str:
    """Collapse pydantic/loader wrappers to the actionable policy sentence."""
    text = str(exc)
    if MODEL_POLICY_STATEMENT in text:
        return MODEL_POLICY_STATEMENT
    return text


def main() -> int:
    warn_if_no_channel("app/model_check.py")
    parser = argparse.ArgumentParser(
        description="Validate the configured industrial PPE checkpoint"
    )
    parser.add_argument(
        "--smoke", action="store_true", help="Also infer a blank frame to verify the runtime"
    )
    args = parser.parse_args()
    try:
        from app.core.config import settings

        # Re-assert the path policy on the configured path before loading anything.
        from app.core.model_policy import validate_model_path
        from app.core.ppe import EXPECTED_MODEL_CLASSES, IGNORED_MODEL_CLASSES

        validate_model_path(settings.PPE_MODEL_PATH)

        from app.core.detector import PPEDetector

        detector = PPEDetector()
        if args.smoke:
            import numpy as np

            detector.detect(np.zeros((640, 640, 3), dtype=np.uint8))
        loaded = set(detector.class_names.values())
        identity = detector.model_identity
        print(
            json.dumps(
                {
                    "status": "ready",
                    "model_path": identity["path"],
                    "identity": identity,
                    "weights": detector.weights_fingerprint,
                    "backend": identity["backend"],
                    "classes": detector.class_names,
                    "loaded_classes": sorted(loaded),
                    "ignored_classes": [name for name in IGNORED_MODEL_CLASSES if name in loaded],
                    "expected_checkpoint_classes": list(EXPECTED_MODEL_CLASSES),
                    "sha256_pin_enforced": bool(settings.PPE_MODEL_SHA256),
                },
                indent=2,
            )
        )
        return 0
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Preflight failed: {_error_message(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
