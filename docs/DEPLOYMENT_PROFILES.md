# Deployment profiles

The application ships as two kinds of process, and which packages you install decides
which kind you get. They are deliberately separate: a process that serves HTTP should not
carry a detector it may never be asked to run.

| Profile | Requirements | What it does | Model in memory |
| --- | --- | --- | --- |
| Web | `requirements/web.txt` | Console, API, violations, queue, reports, sites, users, alerts bookkeeping | never |
| Inference, ONNX | `requirements/onnx.txt` | The same web process plus an ONNX runtime that serves an `.onnx` export | only when a frame is detected |
| Inference, torch | `requirements/base.txt` | The same web process plus torch and ultralytics, for a `.pt` checkpoint | only when a frame is detected |

## Why the split exists

`requirements/base.txt` installs torch, torchvision and ultralytics. That is roughly two
to three gigabytes on disk, and importing torch costs hundreds of megabytes resident
before a single detection runs. On a 512 MB instance the process is killed for memory
while it is only serving screens - Render reports it as
`Ran out of memory (used over 512MB) while running your code`, which from outside looks
like the service going down for no reason. The same ceiling exists on an industrial PC
that was bought for a camera, not for a model.

`PPE_DETECTOR_LAZY=true` defers *loading the weights*. It cannot defer the import, and it
cannot help a process that has no inference stack installed at all. That is what the web
profile is for.

## OpenCV

`requirements/runtime.txt` declares `opencv-python-headless` and nothing else. Do not add
`opencv-python`: ultralytics pulls it in for its own plotting, and two builds of the same
library in one environment is a conflict waiting to happen, plus a second copy resident.
The headless build is the right one on a server because nothing here opens a window.

## Deploying a site that runs detection

1. Install the inference profile on the host that will detect:
   `pip install -r requirements/onnx.txt` (ONNX export) or `requirements/base.txt` (torch).
2. Point it at the artifact: `PPE_MODEL_PATH=Model/best_int8.onnx` (or `.pt`), with
   `PPE_MODEL_BACKEND=auto` or `onnx` to force the runtime.
3. Leave `PPE_DETECTOR_LAZY=true` on a small box. The model is built on the first frame
   that needs it, so the console and the API are usable before that.
4. If the host is too small for the model and the web process together, run the web
   profile on the small host and the inference profile on a second service; they share the
   database and the artifact directory, not a process.

## What a web-profile deployment answers

`POST /api/v1/inference/image`, video uploads and camera inference all answer
`503` with `Detection is not enabled on this deployment: install requirements/onnx.txt or
requirements/base.txt and set PPE_MODEL_PATH`. That is a configuration answer, not a
crash: no ImportError traceback reaches the screen.

`GET /api/v1/meta/process` (platform administrator) reports resident and peak megabytes,
the thread count and whether the detector is loaded, which is how you tell a memory
ceiling from a slow query without shell access.
