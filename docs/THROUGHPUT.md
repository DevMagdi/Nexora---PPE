# Throughput: measured frames per second, 1 / 2 / 4 cameras

This file exists because the repository had no FPS number anywhere, and because the
question "four cameras look frozen on CPU" deserves a measurement rather than an
adjective. Everything below was produced by `scripts/benchmark_inference.py` on the
machine described here; the raw JSON it wrote is next to this file.

## What was measured, and on what

| Item | Value |
| --- | --- |
| CPU | AMD EPYC 9655 96-Core Processor, **1 logical CPU visible to the process** |
| RAM | 2 GB, no GPU |
| OS / Python | Linux 7.3.4 x86-64 / CPython 3.11.18 |
| Runtimes | onnxruntime 1.32.0, OpenCV 5.1.0, numpy 2.4.6 |
| Frame size | 1280x720 (a camera sub-stream) |
| Offered per camera | 25 fps |
| Measured window | 12 s after a 2 s warm-up, per camera count |
| Path measured | `CameraManager` → `InferenceQueue` (1 worker) → `PPEDetector.detect` → annotation → JPEG preview |

The **checkpoint is not this repository's approved PPE export**: that artifact is not in
the repo and cannot be shipped here. A YOLOv8n export (8.7 GFLOPs at 640x640, the same
YOLOv8 output layout the ONNX backend decodes) stands in. Its class names in the run are
a synthetic 80-entry list so the loader's vocabulary check is satisfied; the detection
*content* of these numbers is meaningless, the **timing** is not. Absolute numbers are
this box's; the ratios between camera counts, and the per-frame latency that lets you
recompute capacity for your own checkpoint, are what transfer.

Reproduce (the models are the ultralytics `yolov8n.pt` asset exported with
`YOLO("yolov8n.pt").export(format="onnx", imgsz=640, opset=17)`; the int8 file is that
graph quantized with `onnxruntime.quantization.quantize_static`, QDQ, per-channel):

```bash
python scripts/benchmark_inference.py \
  --model /tmp/bench/yolov8n_fp32.onnx --backend onnx \
  --onnx-classes "$(cat /tmp/bench/onnx_classes.txt)" \
  --cameras 1,2,4 --seconds 12 --warmup 2 --source-fps 25 --width 1280 --height 720 \
  --batch-model /tmp/bench/yolov8n_dynamic.onnx --batch-sizes 1,2,4 \
  --json-out docs/benchmarks/throughput_fp32.json
```

## Result: frames per second, end to end

fp32 ONNX export (`docs/benchmarks/throughput_fp32.json`):

| Cameras | Per camera | Aggregate | Inferences completed | Frames dropped |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 12.17 | 12.17 | 171 | 171 |
| 2 | 9.62 | 19.25 | 272 | 392 |
| 4 | 4.77 | 19.08 | 278 | 1027 |

int8 QDQ export (`docs/benchmarks/throughput_int8.json`):

| Cameras | Per camera | Aggregate | Inferences completed | Frames dropped |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 12.00 | 12.00 | 168 | 173 |
| 2 | 6.08 | 12.17 | 173 | 488 |
| 4 | 2.98 | 11.92 | 177 | 1153 |

Model-only latency through the same detector path (letterbox + session + decode + NMS),
10 samples on one 1280x720 frame:

| Export | Mean | p50 | p95 | Ceiling `1/latency` |
| --- | ---: | ---: | ---: | ---: |
| fp32 | 51.9 ms | 49.5 ms | 71.3 ms | 19.3 fps |
| int8 QDQ | 78.2 ms | 75.2 ms | 105.1 ms | 12.8 fps |

## What the numbers say

1. **One worker is one queue of work.** Aggregate throughput is flat in camera count
   (12.2 → 19.3 → 19.1 fps fp32; 12.0 → 12.2 → 11.9 int8). Adding cameras does not add
   capacity; it divides it. Per camera, four cameras get about a quarter of what one gets.
2. **At one camera the offered rate caps the result, not the model.** With 25 fps offered
   and ~52 ms per frame, every second frame is dropped, which is why one camera measures
   12.2 fps and not 19.3: the camera only offers a frame every 40 ms.
3. **On this CPU the int8 export is slower than fp32** (78.2 ms vs 51.9 ms per frame). The
   docs described int8 as "the deployment target"; that is only true on a CPU whose
   kernels are faster at int8. Measure the export you intend to serve.
4. **Batching is not the fix here.** With a dynamic-batch export, frames per second by
   batch size were 22.5 / 22.1 / 22.3 (fp32) and 14.1 / 13.8 / 12.3 (int8) for batch
   1 / 2 / 4: no gain, and a loss at batch 4. One core is already saturated by one frame,
   so a batch only makes each call longer.
5. **More workers would not be the fix either, for the same reason**: the model object is
   serialised by one lock, and on one core there is nothing to overlap. The measured
   ceiling is `1 / per-frame latency`, so the levers that actually move it are a cheaper
   checkpoint, a smaller input size, or more cores (and on more cores the ONNX session
   already uses them; re-measure with this script on the site's box before promising a
   number).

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
