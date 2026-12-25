# Throughput: measured frames per second, 1 / 2 / 4 cameras

This file exists because the repository had no FPS number anywhere, and because the
question "four cameras look frozen on CPU" deserves a measurement rather than an
adjective. Every number below is copied from the two JSON files in `docs/benchmarks/`,
which record the machine, the graph, its SHA-256 and the exact command that produced
them. `scripts/benchmark_inference.py` produced them.

> **Correction, 25 December 2026.** The headline tables below were measured on a
> **YOLOv8n export used as a stand-in**, because the approved checkpoint was not in the
> repository when they were produced. They are not this product's throughput. Measured on
> the checkpoint we ship, one logical CPU of the same shape does **3.9 frames per second**
> through torch, not 12.2. The stand-in tables are kept because they document the camera
> scaling and batching experiments; read their ratios, never their absolute frames per
> second. The real-checkpoint measurements are in "What the shipped checkpoint actually
> does" at the end of this file.

## What was measured, and on what

| Item | Value |
| --- | --- |
| CPU | AMD EPYC 9655 96-Core Processor, **1 logical CPU visible to the process** |
| RAM | 2 GB, no GPU |
| OS / Python | Linux 7.3.4 x86-64 / CPython 3.11.18 |
| Runtimes | onnxruntime 1.32.0, OpenCV 5.1.0, numpy 2.4.6 |
| Frame size | 1280x720 (a camera sub-stream) |
| Offered per camera | 25 fps |
| Measured window | 12 s after a 2 s warm-up; **every column below covers that window** |
| Path measured | `CameraManager` → `InferenceQueue` (1 worker) → `PPEDetector.detect` → annotation → JPEG preview |

The **checkpoint is not this repository's approved PPE export**: that artifact is not in
the repo and cannot be shipped here. A YOLOv8n export (8.7 GFLOPs at 640x640, the same
YOLOv8 output layout the ONNX backend decodes) stands in. Its class names in the run are
a synthetic 80-entry list so the loader's vocabulary check is satisfied; the detection
*content* of these numbers is meaningless, the **timing** is not. Absolute numbers are
this box's; the ratios between camera counts, and the per-frame latency that lets you
recompute capacity for your own checkpoint, are what transfer.

## How to reproduce

The two graphs are the ultralytics `yolov8n.pt` asset exported to ONNX (opset 17), then
the same graph quantized to int8. Exporting needs `ultralytics` (torch), which is in
`requirements/base.txt` but deliberately **not** in `requirements/test.txt` or
`requirements/onnx.txt`; installing it is a separate step:

```bash
python -m pip install -r requirements/base.txt          # ultralytics + torch, for the export
python - <<'PY'
from ultralytics import YOLO
YOLO("yolov8n.pt").export(format="onnx", imgsz=640, opset=17, dynamic=False)  # -> yolov8n.onnx
YOLO("yolov8n.pt").export(format="onnx", imgsz=640, opset=17, dynamic=True)   # -> dynamic batch
PY
# int8: onnxruntime.quantization.quantize_static(..., quant_format=QDQ, per_channel=True)
```

Then, with the serving dependencies installed (`requirements/onnx.txt`), each table is
one command; the batching block loads the dynamic-batch graph named by `--batch-model`,
and the JSON records which file and SHA-256 that was:

```bash
python scripts/benchmark_inference.py \
  --model /tmp/bench/yolov8n_fp32.onnx --backend onnx \
  --onnx-classes "$(cat /tmp/bench/onnx_classes.txt)" \
  --cameras 1,2,4 --seconds 12 --warmup 2 --source-fps 25 --width 1280 --height 720 \
  --batch-model /tmp/bench/yolov8n_dynamic.onnx --batch-sizes 1,2,4 \
  --json-out docs/benchmarks/throughput_fp32.json
```

## Result: frames per second, end to end

fp32 ONNX export - `docs/benchmarks/throughput_fp32.json`, model `yolov8n_fp32.onnx`:

| Cameras | Per camera | Aggregate | Inferences completed | Frames dropped |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 12.16 | 12.16 | 146 | 146 |
| 2 | 10.00 | 20.00 | 240 | 316 |
| 4 | 4.77 | 19.08 | 229 | 856 |

int8 QDQ export - `docs/benchmarks/throughput_int8.json`, model `yolov8n_int8.onnx`:

| Cameras | Per camera | Aggregate | Inferences completed | Frames dropped |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 12.17 | 12.17 | 146 | 147 |
| 2 | 6.38 | 12.75 | 153 | 406 |
| 4 | 3.08 | 12.33 | 148 | 946 |

Both tables are internally consistent: at one camera, 146 completions over 12.16 fps is
12.0 s, and 146 completed plus 146 dropped is 292 frames over 12.0 s = 24.3 of the 25
fps offered.

Where the time goes, from the same artifacts (`inference.cameras`, model time and queue
wait per camera). Model time is stamped inside the worker thread, so it is the call and
not the wait for a free worker:

| Cameras | fp32 model / wait | int8 model / wait |
| ---: | --- | --- |
| 1 | 47.9 ms / 0.3 ms | 73.0 ms / 0.2 ms |
| 2 | 46.0 / 18.7 and 48.2 / 22.5 | 77.5 / 55.4 and 76.4 / 51.5 |
| 4 | 50.2 / 125.8, 51.2 / 130.9, 50.6 / 139.5, 50.9 / 140.8 | 86.8 / 206.8, 79.3 / 224.0, 81.2 / 218.0, 82.3 / 210.4 |

Four cameras do not make the model slower - it stays at ~50 ms (fp32) - they make each
camera wait two to three times as long for its turn.

Model-only latency through the same detector path (letterbox + session + decode + NMS),
10 samples on one 1280x720 frame:

| Export | Mean | p50 | p95 | Ceiling `1/latency` |
| --- | ---: | ---: | ---: | ---: |
| fp32 | 48.3 ms | 46.1 ms | 68.4 ms | 20.7 fps |
| int8 QDQ | 76.6 ms | 72.2 ms | 111.4 ms | 13.1 fps |

Batching: one dynamic-batch session, N frames per `run()`, frames per second per frame.
Each block below is from the artifact that names its own graph. **These are
`session.run` alone** - no letterbox, decode, NMS, annotation or JPEG - so they sit above
the end-to-end figures above (fp32 batching is 22-23 fps against a 20.7 fps pipeline
ceiling) and must not be read as achievable through the pipeline:

| Batch size | fp32 (`yolov8n_dynamic.onnx`) | int8 (`yolov8n_dynamic_int8.onnx`) |
| ---: | ---: | ---: |
| 1 | 22.88 | 14.02 |
| 2 | 23.43 | 14.05 |
| 4 | 23.32 | 13.99 |

## What the numbers say

1. **One worker is one queue of work.** Aggregate throughput is flat in camera count
   (12.2 → 20.0 → 19.1 fps fp32; 12.2 → 12.8 → 12.3 int8). Adding cameras does not add
   capacity; it divides it. Four cameras get about a quarter of what one camera gets.
2. **At one camera the offered rate caps the result, not the model.** With 25 fps offered
   and ~48 ms per frame, roughly every second frame is dropped, which is why one camera
   measures 12.2 fps and not 20.7: the camera only offers a frame every 40 ms.
3. **On this CPU the int8 export is slower than fp32** (76.6 ms vs 48.3 ms per frame).
   The code called int8 "the deployment target"; that is only true on a CPU whose kernels
   are faster at int8. Measure the export you intend to serve.
4. **Batching is not the fix here.** Frames per second per frame were 22.88 / 23.43 /
   23.32 (fp32) and 14.02 / 14.05 / 13.99 (int8) at batch 1 / 2 / 4, measured on the
   session alone: no gain. One core is already saturated by one frame, so a batch only
   makes each call longer.
5. **More workers would not be the fix either, for the same reason**: the model object is
   serialised by one lock, and on one core there is nothing to overlap. The measured
   ceiling is `1 / per-frame latency`, so the levers that actually move it are a cheaper
   checkpoint, a smaller input size, or more cores (on more cores the ONNX session already
   uses them; re-measure with this script on the site's box before promising a number).

## What changed in the code because of this

- The camera loop now **reads ahead**: the reader keeps pulling frames while the model
  works, and a frame that arrives while that camera is still busy is dropped and counted
  (`app/camera/manager.py`, `InferenceQueue.note_dropped`). Before, the loop awaited its
  own inference before reading the next frame, so the drop path could never fire and a
  slow model made the decoder buffer grow instead - the preview drifted behind the site
  while every camera still looked connected.
- `frames_dropped` and `inferences_completed` are exposed in `/api/v1/metrics`
  (`inference`) and as `mantik_inference_completed` / `mantik_inference_dropped` on
  `/api/v1/metrics/prometheus`.
- Model time and the wait for the model are recorded separately
  (`entry.last_inference_ms`, `entry.last_queue_wait_ms`), with model time stamped inside
  the worker thread so a frame queued behind another camera is not charged to the model;
  the old single number logged the wait as inference time. The table above shows the two
  moving apart as they should: the model stays at ~50 ms while the wait grows to ~140 ms
  at four cameras.

## Limits of this measurement

- One logical CPU. On a multi-core box the absolute numbers are different; the shape
  (flat aggregate, per-camera division, batching ≈ neutral) is what to expect, and the
  script is what to run there.
- Synthetic sources that pace frames like a camera; the model, the queue, the loop,
  annotation and JPEG encoding are the production code.
- This is not an accuracy measurement. It says nothing about detection quality.

## What the shipped checkpoint actually does

Everything above measures a stand-in. This section measures `Model/ppe.pt`, the weights
this repository serves by default: 13 classes, sha256 `ac162a4c...`, 1280x720 frames, 25 fps offered,
the same 20 real frames through every path, full ultralytics predict so letterbox, session,
decode and NMS are inside every number. Artifact:
`docs/benchmarks/real_checkpoint_latency.json`.

| How the checkpoint is served | Mean | p95 | Frames/s on one core |
| --- | ---: | ---: | ---: |
| `Model/ppe.pt`, torch (the default install) | 257.5 ms | 264.8 ms | 3.9 |
| ONNX export, fp32, static | 389.6 ms | 398.8 ms | 2.57 |
| ONNX export, int8 QDQ, detection head kept in float | 114.1 ms | 114.8 ms | 8.77 |

Exporting to ONNX and stopping there makes the box slower, not faster: the fp32 export of
these weights is 1.5 times slower than the torch checkpoint it came from. The quantization
step is what buys the speed, and the export is only the container it needs.

End to end through the production path (`CameraManager`, queue, annotation, JPEG) on the
int8 export, 12 s window after a 2 s warm-up. Artifact:
`docs/benchmarks/throughput_real_int8.json`, model sha256 `92ecdfd6...` (26.6 MB, 13 class
columns).

| Cameras | Per camera fps | Aggregate fps | Inferences completed | Frames dropped | Model / queue wait per camera |
| ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 7.75 | 7.75 | 93 | 198 | 117.6 / 0.3 ms |
| 2 | 4.08 | 8.16 | 98 | 463 | 122.1 / 93.7 and 120.6 / 90.0 ms |
| 4 | 2.00 | 7.92 | 95 | 992 | 125.2 / 358.6, 123.8 / 352.3, 126.6 / 345.1, 125.9 / 363.9 ms |

The shape is the same as the stand-in's and it is the important part: aggregate throughput
is flat in camera count (7.75 to 8.16 to 7.92 fps). One worker is one queue of work, so
adding cameras divides capacity rather than adding it. Model time stays at about 120-126 ms;
what grows is the wait for the worker, to about 360 ms per frame at four cameras.

### What a plant should expect: the tail, not the average

A 25 fps stream is offered and the pipeline analyses what it has capacity for; the rest is
dropped and counted. Read the table below as a sampling interval, not a frame rate.

| Cameras on one box | Frames analysed per camera per second | One analysed frame every | Frames analysed during a 3-second violation |
| ---: | ---: | ---: | ---: |
| 1 | 7.75 | 129 ms | ~23 |
| 2 | 4.08 | 245 ms | ~12 |
| 4 | 2.00 | 500 ms | ~6 |

At four cameras the system looks at each camera twice a second: a three-second event is seen
about six times, and a half-second event can fall entirely between two analysed frames and
be missed. Whether a given rule fires also depends on that rule's own requirement, which is
configured per site; the table says how much evidence the pipeline can supply, not how the
rule scores it. What changes with more cores: the ONNX session uses them, so the ceiling
moves with cores rather than with camera count, and the number to quote for a new box is
`1000 / per-frame latency` measured on that box with `scripts/benchmark_inference.py`.

### What int8 costs in accuracy

Measured with `scripts/measure_accuracy.py`, the same 90-image GSNVB90 test split behind
every accuracy number in this project, 623 scored ground-truth boxes, shipped checkpoint
against an int8 QDQ export of it with the detection head excluded from quantization.

| Class | torch fp32 AP50 | int8 AP50 | Delta AP50 | torch recall | int8 recall |
| --- | ---: | ---: | ---: | ---: | ---: |
| Person | 0.8726 | 0.7986 | -0.074 | 179 / 214 | 150 / 214 |
| Hardhat | 0.9004 | 0.6994 | -0.201 | 132 / 195 | 91 / 195 |
| NO-Hardhat | 0.6400 | 0.2695 | -0.371 | 12 / 24 | 6 / 24 |
| Safety Vest | 0.8943 | 0.7379 | -0.156 | 91 / 129 | 62 / 129 |
| NO-Safety Vest | 0.6741 | 0.5113 | -0.163 | 26 / 61 | 16 / 61 |
| **mAP50** | **0.7963** | **0.6033** | **-0.193** | | |

Two things have to be said together, because either alone is misleading.

**Excluding the detection head from quantization is what makes the export work at all.**
Quantizing the whole graph, head included, produces a model that returns zero boxes on a
frame where fp32 returns 19, and zero even at a 0.001 confidence floor: the class-score
branch does not survive quantization. The recipe below keeps the head in float. An int8
export built without that exclusion is a silent, permanently empty detector.

**With the head excluded, the speed is real and so is the cost.** int8 is 1.65 times faster
and 0.76 times the mAP. The negative classes are the worst hit - NO-Hardhat halves from 12
boxes to 6, NO-Safety Vest loses 0.163 AP - and those are the classes the alert rule reads,
so the loss lands where the product makes decisions. Person loses 29 boxes of recall out of
214, and Person is the class that must not regress.

What that means for a site:

- **Serve the torch checkpoint.** It is the path measured for both throughput and accuracy,
  at 3.9 frames per second per core on this box.
- Do not serve an fp32 export of these weights: it is slower than torch (2.57 fps) and buys
  nothing.
- int8 is an option, not a default: 1.65 times the frames for 19 mAP points is a trade a
  plant manager can accept for a review feed and should not accept for an alerting system.
  A site that wants it should run `scripts/measure_accuracy.py` on its own footage with both
  exports and decide with that table in front of it.
- The calibration set should be the site's own cameras. These numbers were calibrated on 16
  frames of the evaluation split itself, which is generous to the export.

For whoever picks this up next: 1.65 times the speed for 0.76 times the mAP is a poor trade
at this model size, and it is a sign the checkpoint is too heavy for the box rather than a
sign quantization is bad. A smaller model trained natively at 640 would very likely beat the
int8 export of this one on both axes, and that is a training decision, not a quantization
one.

### How to build the int8 export

The application already prefers the ONNX path for an `.onnx` file (`PPE_MODEL_BACKEND=auto`
selects by suffix), so the only thing that was missing was someone telling the operator to
make the export. From the repository root, with the training dependencies installed, export
`Model/ppe.pt` to ONNX at 640 with `ultralytics` (`YOLO("Model/ppe.pt").export(format="onnx",
imgsz=640, opset=17, dynamic=False)`), then quantize that export with the snippet below,
calibrated on frames from the site's own cameras. The snippet is the exact one that produced
the numbers above, with the head exclusion that makes the export work.

```python
import glob, cv2, numpy as np, onnx
from onnxruntime.quantization import quantize_static, QuantFormat, QuantType, CalibrationDataReader


class R(CalibrationDataReader):
    def __init__(self, frames, n=8):
        self.d = []
        for f in frames[:n]:
            im = cv2.resize(cv2.imread(f), (640, 640))
            self.d.append({"images": np.ascontiguousarray(
                im[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0)})
        self.i = 0

    def get_next(self):
        if self.i >= len(self.d):
            return None
        self.i += 1
        return self.d[self.i - 1]


# keep the Detect head in float: quantizing it produces an export with no detections
head = [n.name for n in onnx.load("Model/ppe.onnx").graph.node if n.name.startswith("/model.22")]
quantize_static("Model/ppe.onnx", "Model/ppe_int8.onnx", R(sorted(glob.glob("/frames/*.jpg"))),
                quant_format=QuantFormat.QDQ, per_channel=True,
                weight_type=QuantType.QInt8, activation_type=QuantType.QUInt8,
                nodes_to_exclude=head)
```

The `nodes_to_exclude` argument is not optional. Install the result the normal way
(`PPE_MODEL_PATH=Model/ppe_int8.onnx`, pin `PPE_MODEL_SHA256`,
`python -m app.model_check --smoke`) and confirm with `GET /api/v1/meta/system` that
`model_identity.backend` is `onnx` and `classes` lists all 13 columns. `PPE_ONNX_CLASSES`
must list the export's names in class-id order; the loader refuses to start when the count
disagrees with the graph. Quantizing a graph this size needs about 2 GB of free memory, and
the head exclusion needs more than that, so build it on a box with headroom rather than on
the 2 GB reference box.
