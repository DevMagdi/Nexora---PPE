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
| 2 | 10.17 | 20.33 | 244 | 309 |
| 4 | 5.00 | 19.99 | 240 | 846 |

int8 QDQ export - `docs/benchmarks/throughput_int8.json`, model `yolov8n_int8.onnx`:

| Cameras | Per camera | Aggregate | Inferences completed | Frames dropped |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 12.17 | 12.17 | 146 | 147 |
| 2 | 6.46 | 12.92 | 155 | 409 |
| 4 | 3.17 | 12.67 | 152 | 948 |

Both tables are internally consistent: at one camera, 146 completions over 12.16 fps is
12.0 s, and 146 completed plus 146 dropped is 292 frames over 12.0 s = 24.3 of the 25
fps offered.

Model-only latency through the same detector path (letterbox + session + decode + NMS),
10 samples on one 1280x720 frame:

| Export | Mean | p50 | p95 | Ceiling `1/latency` |
| --- | ---: | ---: | ---: | ---: |
| fp32 | 53.9 ms | 45.6 ms | 125.1 ms | 18.6 fps |
| int8 QDQ | 74.5 ms | 71.7 ms | 101.6 ms | 13.4 fps |

Batching: one dynamic-batch session, N frames per `run()`, frames per second per frame.
Each block below is from the artifact that names its own graph:

| Batch size | fp32 (`yolov8n_dynamic.onnx`) | int8 (`yolov8n_dynamic_int8.onnx`) |
| ---: | ---: | ---: |
| 1 | 24.35 | 14.47 |
| 2 | 24.20 | 14.33 |
| 4 | 23.52 | 13.86 |

## What the numbers say

1. **One worker is one queue of work.** Aggregate throughput is flat in camera count
   (12.2 → 20.3 → 20.0 fps fp32; 12.2 → 12.9 → 12.7 int8). Adding cameras does not add
   capacity; it divides it. Four cameras get about a quarter of what one camera gets.
2. **At one camera the offered rate caps the result, not the model.** With 25 fps offered
   and ~54 ms per frame, roughly every second frame is dropped, which is why one camera
   measures 12.2 fps and not 18.6: the camera only offers a frame every 40 ms.
3. **On this CPU the int8 export is slower than fp32** (74.5 ms vs 53.9 ms per frame).
   The code called int8 "the deployment target"; that is only true on a CPU whose kernels
   are faster at int8. Measure the export you intend to serve.
4. **Batching is not the fix here.** Frames per second per frame were 24.35 / 24.20 /
   23.52 (fp32) and 14.47 / 14.33 / 13.86 (int8) at batch 1 / 2 / 4: no gain, and a small
   loss at batch 4. One core is already saturated by one frame, so a batch only makes
   each call longer.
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
  (`entry.last_inference_ms`, `entry.last_queue_wait_ms`); the old single number logged
  the wait as inference time.

## Limits of this measurement

- One logical CPU. On a multi-core box the absolute numbers are different; the shape
  (flat aggregate, per-camera division, batching ≈ neutral) is what to expect, and the
  script is what to run there.
- Synthetic sources that pace frames like a camera; the model, the queue, the loop,
  annotation and JPEG encoding are the production code.
- This is not an accuracy measurement. It says nothing about detection quality.
