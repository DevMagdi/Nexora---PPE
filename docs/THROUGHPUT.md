# Throughput: measured frames per second, 1 / 2 / 4 cameras

This file exists because the repository had no FPS number anywhere, and because the
question "four cameras look frozen on CPU" deserves a measurement rather than an
adjective. Every number below is copied from the JSON files in `docs/benchmarks/`,
which record the machine, the graph, its SHA-256 and the exact command that produced
them.

## Correction: the previous headline was measured on a stand-in

The earlier version of this document reported 12.2 frames per second at one camera and
20.0 aggregate at two. Those numbers were real measurements of a **yolov8n** export used
as a stand-in, because the approved PPE checkpoint was not in the repository at the
time. They are **not this product's throughput** and they were wrong in the product's
favour: the checkpoint we ship is a larger graph, and on the same box it does not reach
12 frames per second on any path. A plant that sized an install from that table would
have been promised roughly five times the capacity it gets from the default checkpoint,
and about 1.4 times the capacity it gets from the recommended one.

Everything below is measured on the checkpoint this repository actually serves.

## What was measured, and on what

| Item | Value |
| --- | --- |
| CPU | AMD EPYC 9755 128-Core Processor, **1 logical CPU visible to the process** |
| RAM | 2 GB, no GPU |
| OS / Python | Linux 7.3.4 x86-64 / CPython 3.10.12 |
| Runtimes | onnxruntime 1.23.2, OpenCV 5.1.0, numpy 2.2.6, torch 2.14.1+cpu |
| Frame size | 1280x720 (a camera sub-stream) |
| Offered per camera | 25 fps |
| Measured window | 12 s after a 2 s warm-up; **every column below covers that window** |
| Checkpoint | `Model/ppe.pt`, the shipped 13-class weights, sha256 `ac162a4c...` |
| Exports measured | ONNX fp32 (static, opset 17) and the same graph quantized int8 QDQ, per-channel, calibrated on 8 real frames |
| Path measured | `CameraManager` → `InferenceQueue` (1 worker) → `PPEDetector.detect` → annotation → JPEG preview |

## Per-frame latency, the same 20 real frames, three ways to serve one checkpoint

Full ultralytics predict on each path, so letterbox, session, decode and NMS are inside
the number. Artifact: `docs/benchmarks/real_checkpoint_latency.json`.

| How the checkpoint is served | Mean | p95 | Ceiling `1/latency` |
| --- | ---: | ---: | ---: |
| `Model/ppe.pt`, torch (the default install) | 257.5 ms | 264.8 ms | 3.9 fps |
| ONNX fp32 export | 389.6 ms | 398.8 ms | 2.57 fps |
| ONNX int8 QDQ export | 114.1 ms | 114.8 ms | 8.77 fps |

The int8 export is 2.3 times faster than the torch checkpoint and 3.4 times faster than
the fp32 export of the same weights. Exporting to ONNX and stopping there makes the box
slower, not faster; the quantization step is what buys the speed, and the export is only
the container it needs.

**But the speed is bought with accuracy, and the price is too high to make int8 the
default.** See "What int8 costs in accuracy" below: with the detection head kept in float
the export works and is 1.65 times faster, and it is 19 mAP50 points worse overall, 7.4 AP
on Person and half the NO-Hardhat recall. The default install (torch, 3.9 fps) remains the
path we recommend; int8 is an option for a site that measures it on its own footage.

## End to end: frames per second, 1 / 2 / 4 cameras, int8 ONNX

Read this table as the shape of the pipeline at a ~114 ms model, which is what a
head-excluded int8 export of these weights costs. The model measured here is not the one
whose accuracy is reported below (that export was built later, on a box with more memory),
so treat these as the frame rates to expect from an int8 export at that latency, not as a
served artifact's certificate.

Artifact: `docs/benchmarks/throughput_real_int8.json`, model sha256
`92ecdfd6...` (26.6 MB, 13 class columns).

| Cameras | Per camera fps | Aggregate fps | Inferences completed | Frames dropped | Model / queue wait per camera |
| ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 7.75 | 7.75 | 93 | 198 | 117.6 ms / 0.3 ms |
| 2 | 4.08 | 8.16 | 98 | 463 | 122.1 / 93.7 and 120.6 / 90.0 ms |
| 4 | 2.00 | 7.92 | 95 | 992 | 125.2 / 358.6, 123.8 / 352.3, 126.6 / 345.1, 125.9 / 363.9 ms |

Model-only latency through the detector path, 10 samples on one 1280x720 frame: mean
118.9 ms, p50 114.6 ms, p95 146.7 ms, ceiling 8.41 fps.

The shape is the same as before and it is the important part: **aggregate throughput is
flat in camera count** (7.75 → 8.16 → 7.92 fps). One worker is one queue of work, so
adding cameras does not add capacity, it divides it. Model time stays at ~120-126 ms;
what grows is the wait for the worker, to ~360 ms per frame at four cameras.

## What a plant should expect: the tail, not the average

A 25 fps stream is offered, and the pipeline analyses what it has capacity for. The rest
is dropped and counted (`frames_dropped` above), by design: a slow model must not make
the preview drift behind the site.

| Cameras on one box | Frames analysed per camera per second | One analysed frame every | Frames analysed during a 3-second violation |
| ---: | ---: | ---: | ---: |
| 1 | 7.75 | 129 ms | ~23 |
| 2 | 4.08 | 245 ms | ~12 |
| 4 | 2.00 | 500 ms | ~6 |

Read that as a sampling interval, not as a frame rate. At four cameras the system looks
at each camera twice a second, so an event that lasts three seconds is seen about six
times, and an event that lasts half a second can fall entirely between two analysed
frames and be missed. Whether a given rule fires also depends on that rule's own
requirement (how many frames or how long a condition must hold), which is configured per
site; the table above says how much evidence the pipeline can supply, not how the rule
scores it.

What changes with more cores: the ONNX session uses them, so the ceiling moves with
cores rather than with camera count. The number to quote for a new box is
`1000 / per-frame latency` for that box's cores, measured with
`scripts/benchmark_inference.py` on the site's own hardware before promising anything.
On one core, plan one camera per box for anything approaching real-time, and treat four
cameras on one core as a review feed at two frames a second per camera.

## What int8 costs in accuracy

Measured with `scripts/measure_accuracy.py`, the same harness and the same 90-image
GSNVB90 test split behind every accuracy number in this project, on the shipped torch
checkpoint and on an int8 QDQ export of it with the detection head excluded from
quantization. 623 scored ground-truth boxes.

| Class | torch fp32 AP50 | int8 AP50 | Δ AP50 | torch recall | int8 recall |
| --- | ---: | ---: | ---: | ---: | ---: |
| Person | 0.8726 | 0.7986 | -0.074 | 179 / 214 | 150 / 214 |
| Hardhat | 0.9004 | 0.6994 | -0.201 | 132 / 195 | 91 / 195 |
| NO-Hardhat | 0.6400 | 0.2695 | -0.371 | 12 / 24 | 6 / 24 |
| Safety Vest | 0.8943 | 0.7379 | -0.156 | 91 / 129 | 62 / 129 |
| NO-Safety Vest | 0.6741 | 0.5113 | -0.163 | 26 / 61 | 16 / 61 |
| **mAP50** | **0.7963** | **0.6033** | **-0.193** | | |

Two things have to be said together, because either one alone is misleading.

**Excluding the detection head from quantization is what makes the export work at all.**
Quantizing the whole graph, head included, produces a model that returns zero boxes on
a frame where fp32 returns 19, and zero even at a 0.001 confidence floor: the class-score
branch does not survive quantization. With the head kept in float the export detects, and
the recipe below does that. Building an int8 export without that exclusion will give you a
silent, permanently empty detector.

**With the head excluded, the speed is real and so is the cost.** int8 is 1.65 times faster
and 0.76 times the mAP. The negative classes are the worst hit - NO-Hardhat halves from
12 boxes to 6, NO-Safety Vest loses 0.163 AP - and those are the classes the alert rule
reads, so the loss lands exactly where the product makes decisions. Person loses 29 boxes
of recall out of 214, which on this product is the class that must not regress.

What that means for a site:

- **Serve the torch checkpoint.** It is the path measured for both throughput and accuracy,
  at 3.9 frames per second per core on this box.
- Do not serve an fp32 ONNX export of these weights: it is slower than torch (2.57 fps) and
  buys nothing.
- int8 is an option, not a default: 1.65 times the frames for 19 mAP points is a trade a
  plant manager can accept for a review feed and should not accept for an alerting system.
  A site that wants it should run `scripts/measure_accuracy.py` on its own footage with
  both exports and decide with that table in front of it.
- The calibration set should be the site's own cameras. The numbers above were calibrated
  on 16 frames of the evaluation split itself, which is generous to the export; a real
  calibration set is unlikely to make it better.

For whoever picks this up next: 1.65 times the speed for 0.76 times the mAP is a poor trade
at this model size, and it is a sign the checkpoint is too heavy for the box rather than a
sign quantization is bad. A smaller model trained natively at 640 would very likely beat the
int8 export of this one on both axes, and that is a training decision, not a quantization
one.

## How to try the int8 export

The application already prefers the ONNX path for an `.onnx` file
(`PPE_MODEL_BACKEND=auto` selects by suffix), so the only thing that was missing was
someone telling the operator to make the export. From the repository root, with the
training dependencies installed:

```bash
python - <<'PY'
from ultralytics import YOLO
YOLO("Model/ppe.pt").export(format="onnx", imgsz=640, opset=17, dynamic=False)
PY
# int8 QDQ quantization of that export, calibrated on frames from the site's own cameras
python - <<'PY'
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
        if self.i >= len(self.d): return None
        self.i += 1; return self.d[self.i - 1]
# keep the Detect head in float: quantizing it produces an export with no detections
head = [n.name for n in onnx.load("Model/ppe.onnx").graph.node if n.name.startswith("/model.22")]
quantize_static("Model/ppe.onnx", "Model/ppe_int8.onnx", R(sorted(glob.glob("/frames/*.jpg"))),
                quant_format=QuantFormat.QDQ, per_channel=True,
                weight_type=QuantType.QInt8, activation_type=QuantType.QUInt8,
                nodes_to_exclude=head)
PY
```

The `nodes_to_exclude` argument below is not optional: without it the export returns no
detections at all. With it, the export works and costs 19 mAP50 against fp32, so read the
accuracy section before installing it. Installing it is the normal route (`PPE_MODEL_PATH=Model/ppe_int8.onnx`, pin
`PPE_MODEL_SHA256`, `python -m app.model_check --smoke`) and confirm with
`GET /api/v1/meta/system` that `model_identity.backend` is `onnx` and `classes` lists all
13 columns. `PPE_ONNX_CLASSES` must list the export's names in class-id order; the loader
refuses to start when the count disagrees with the graph.

Two notes on the quantization step: it needs roughly 2 GB of free memory for a graph of
this size, and the calibration frames should come from the site's own cameras, because
the activation ranges of an industrial scene are not the ranges of a stock photo.

## What changed in the code because of the earlier measurement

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
  the worker thread so a frame queued behind another camera is not charged to the model.

## Limits of this measurement

- One logical CPU. On a multi-core box the absolute numbers are different and higher;
  the shape (flat aggregate, per-camera division, queue wait growing with cameras) is
  what to expect, and the script is what to run there.
- Synthetic sources that pace frames like a camera; the model, the queue, the loop,
  annotation and JPEG encoding are the production code.
- This is not an accuracy measurement, except where the accuracy section above reports
  one: the int8 export was measured and costs 19 mAP50, which is why it is not the
  recommended path. Any future export needs the same per-class validation before a site
  serves it.
- The old stand-in artifacts (`throughput_fp32.json`, `throughput_int8.json`) are kept
  because they document the earlier batching and camera-scaling experiments. Their model
  was a yolov8n stand-in: read their ratios, never their absolute frames per second.
