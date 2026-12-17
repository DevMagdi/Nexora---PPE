# Throughput: measured frames per second, 1 / 2 / 4 cameras

This file exists because the repository had no FPS number anywhere, and because the
question "four cameras look frozen on CPU" deserves a measurement rather than an
adjective. Every number below is copied from the two JSON files in `docs/benchmarks/`,
which record the machine, the graph, its SHA-256 and the exact command that produced
them. `scripts/benchmark_inference.py` produced them.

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
