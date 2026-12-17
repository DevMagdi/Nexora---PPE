"""Build the CI-only checkpoint stub the serving stage runs against.

The serving stage starts the real application, and the application fails closed without a
checkpoint. The approved `Model/ppe.pt` is a deployment artifact: it is not in this repository,
it must not be downloaded by CI, and it must not be committed as a stand-in. So the stage builds
this file instead: a hand-built ONNX graph with the exported detector's input and output shape
that returns three fixed anchors for any frame.

What it proves: onnxruntime loads a checkpoint, the class contract in `app/core/detector.py`
accepts it, and the process starts and serves with a detector in place. What it does not prove,
and must never be read as proving: accuracy, or anything about inference quality. It reads no
pixels, it was never trained, and it is not the approved weight.

The file is generated, not committed (`.gitignore`: `tests/serving/*.onnx`), and it is never
given a `PPE_MODEL_SHA256` pin: that pin is the production guard for the real artifact, and
pinning a CI stub would weaken it.

    python tests/serving/build_stub_onnx.py [--output PATH]

Requires the `onnx` package, which `requirements/serving.txt` installs for this stage only.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

DEFAULT_OUTPUT = Path(__file__).with_name("ppe_ci_stub.onnx")

# The class order the graph is built against: app.core.config.PPE_ONNX_CLASSES default.
# 0 Person, 1 goggles, 2 helmet, 3 no-goggles, 4 no-helmet, 5 no-vest, 6 vest
CLASSES = ("Person", "goggles", "helmet", "no-goggles", "no-helmet", "no-vest", "vest")
ANCHORS = 3
INPUT_SIZE = 640

# (cx, cy, w, h, class_id, confidence) in input pixels, letterbox space.
FIXED_ANCHORS = (
    (320.0, 320.0, 200.0, 400.0, 0, 0.99),  # a person, mid-frame
    (320.0, 180.0, 60.0, 60.0, 4, 0.95),  # no helmet, at that person's head
)


def build() -> onnx.ModelProto:
    output = np.zeros((1, 4 + len(CLASSES), ANCHORS), dtype=np.float32)
    for anchor, (cx, cy, width, height, class_id, confidence) in enumerate(FIXED_ANCHORS):
        output[0, 0, anchor] = cx
        output[0, 1, anchor] = cy
        output[0, 2, anchor] = width
        output[0, 3, anchor] = height
        output[0, 4 + class_id, anchor] = confidence
    # The third anchor stays all zeros: a below-threshold anchor the decode must drop.

    graph = helper.make_graph(
        nodes=[
            helper.make_node(
                "Constant",
                inputs=[],
                outputs=["output0"],
                value=numpy_helper.from_array(output, name="fixed_anchors"),
            )
        ],
        name="ppe_ci_stub",
        inputs=[
            helper.make_tensor_value_info(
                "images", TensorProto.FLOAT, [1, 3, INPUT_SIZE, INPUT_SIZE]
            )
        ],
        outputs=[helper.make_tensor_value_info("output0", TensorProto.FLOAT, list(output.shape))],
    )
    model = helper.make_model(
        graph,
        opset_imports=[helper.make_opsetid("", 13)],
        producer_name="nexora-ci-stub",
        ir_version=8,
    )
    model.doc_string = (
        "CI-only checkpoint stub. Fixed anchors, reads no pixels, carries no accuracy. "
        "Not the approved weight and not a substitute for it."
    )
    onnx.checker.check_model(model)
    return model


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the CI-only ONNX checkpoint stub")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="where to write the stub (default: next to this script, git-ignored)",
    )
    args = parser.parse_args()

    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(build(), output)
    print(f"wrote {output} ({output.stat().st_size} bytes)")
    print(f"sha256 {hashlib.sha256(output.read_bytes()).hexdigest()} (reported, never pinned)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
