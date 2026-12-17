"""Measure inference throughput end to end: frames per second per camera count.

The question this answers is the one a site asks: "with this box and this checkpoint,
how many frames per second does one camera get, and what happens at two and at four?"
It runs the production path - `CameraManager`, `InferenceQueue`, the shared detector,
annotation and JPEG encoding - against synthetic cameras that deliver frames at a fixed
rate, so the number includes everything a real frame goes through.

Usage (from the repository root, with the deployment dependencies installed):

    python scripts/benchmark_inference.py \
        --model Model/best_int8.onnx \
        --cameras 1,2,4 --seconds 20 --source-fps 25 --width 1280 --height 720 \
        --batch-model /tmp/yolov8n_dynamic.onnx --batch-sizes 1,2,4 \
        --json-out docs/benchmarks/throughput.json

`--batch-model` is optional: it is a dynamic-batch ONNX export of the same graph, used
only for the batching experiment (what a batched worker would buy on this box).

The synthetic cameras are the only synthetic part: they pace themselves like a camera
and hand over a fixed frame, so the measurement is repeatable. Nothing here changes the
application; it drives the same classes the service runs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class SyntheticCamera:
    """A camera that delivers one frame per 1/fps seconds, like a sub-stream."""

    exhausted = False
    reconnect_allowed = False

    def __init__(self, frame: np.ndarray, fps: float) -> None:
        self._frame = frame
        self._period = 1.0 / fps if fps > 0 else 0.0
        self._released = False

    async def connect(self) -> bool:
        return True

    async def read_frame(self) -> np.ndarray:
        if self._period:
            await asyncio.sleep(self._period)
        return self._frame

    async def release(self) -> None:
        self._released = True

    @property
    def is_open(self) -> bool:
        return not self._released


def _read_cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _cgroup_cpu_limit() -> float | None:
    """The CPU allowance the container/VM actually has, when it is limited."""
    for path, scale in (
        ("/sys/fs/cgroup/cpu.max", None),  # cgroup v2: "quota period"
        ("/sys/fs/cgroup/cpu/cpu.cfs_quota_us", 1),
        ("/sys/fs/cgroup/cpu/cpu.cfs_period_us", 1),
    ):
        try:
            text = Path(path).read_text().strip()
        except OSError:
            continue
        if path.endswith("cpu.max"):
            quota, _, period = text.partition(" ")
            if quota == "max":
                return None
            try:
                return round(int(quota) / int(period), 2)
            except (ValueError, ZeroDivisionError):
                return None
        if scale == 1 and path.endswith("cfs_quota_us"):
            quota = text
            try:
                period = Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text().strip()
                if int(quota) > 0:
                    return round(int(quota) / int(period), 2)
            except (OSError, ValueError, ZeroDivisionError):
                return None
    return None


def machine_report() -> dict:
    try:
        import cv2
        import numpy
    except ImportError:  # pragma: no cover - the script is run where the app is installed
        cv2 = numpy = None  # type: ignore[assignment]
    onnxruntime_version = None
    try:
        import onnxruntime

        onnxruntime_version = onnxruntime.__version__
    except ImportError:
        pass
    try:
        import torch

        torch_version = torch.__version__
    except ImportError:
        torch_version = None
    return {
        "cpu_model": _read_cpu_model(),
        "logical_cpus": os.cpu_count(),
        "cgroup_cpu_limit": _cgroup_cpu_limit(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "opencv": getattr(cv2, "__version__", None),
        "numpy": getattr(numpy, "__version__", None),
        "onnxruntime": onnxruntime_version,
        "torch": torch_version,
    }


def measure_latency(detector, frame: np.ndarray, samples: int) -> dict:
    """Model-only latency: repeated `detect` calls on one frame, no queue in the way."""
    timings: list[float] = []
    for _ in range(samples):
        started = time.perf_counter()
        detector.detect(frame)
        timings.append((time.perf_counter() - started) * 1000)
    timings.sort()
    return {
        "samples": len(timings),
        "mean_ms": round(statistics.fmean(timings), 1),
        "p50_ms": round(timings[len(timings) // 2], 1),
        "p95_ms": round(timings[min(len(timings) - 1, int(len(timings) * 0.95))], 1),
        "min_ms": round(timings[0], 1),
        "max_ms": round(timings[-1], 1),
        "one_over_mean_fps": round(1000 / statistics.fmean(timings), 2),
    }


async def measure_cameras(
    detector,
    *,
    cameras: int,
    seconds: float,
    source_fps: float,
    width: int,
    height: int,
    warmup_seconds: float,
) -> dict:
    """End to end through the production loop: source -> queue -> detector -> preview."""
    from app.camera.manager import CameraManager

    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[:, :, 0] = 40
    frame[height // 4 : height // 2, width // 4 : width // 2] = 200  # something to look at

    manager = CameraManager(detector)
    manager._build_source = lambda *_a, **_k: SyntheticCamera(frame, source_fps)  # type: ignore[method-assign]
    try:
        for camera_id in range(1, cameras + 1):
            await manager.start_camera(
                camera_id, "rtsp", f"rtsp://192.168.10.20:554/cam{camera_id}"
            )
        await asyncio.sleep(warmup_seconds)

        # Every counter below is snapshotted after the warm-up, so the fps columns and the
        # inference/drop columns describe the same measured window. Taking them before the
        # warm-up made the two sets of columns disagree with each other.
        baseline = {cid: entry.frame_seq for cid, entry in manager._entries.items()}
        completed_before = manager._inference.completed
        dropped_before = manager._inference.dropped
        started = time.perf_counter()
        await asyncio.sleep(seconds)
        elapsed = time.perf_counter() - started
        deltas = {
            cid: manager._entries[cid].frame_seq - baseline.get(cid, 0) for cid in manager._entries
        }
        per_camera = {str(cid): round(count / elapsed, 2) for cid, count in deltas.items()}
        aggregate = round(sum(deltas.values()) / elapsed, 2)
        return {
            "cameras": cameras,
            "source_fps_per_camera": source_fps,
            "seconds": round(elapsed, 2),
            "per_camera_fps": per_camera,
            "aggregate_fps": aggregate,
            "per_camera_fps_mean": round(statistics.fmean(per_camera.values()), 2),
            "inferences_completed": manager._inference.completed - completed_before,
            "frames_dropped": manager._inference.dropped - dropped_before,
            "inference": manager.inference_stats(),
        }
    finally:
        await manager.stop()


def measure_batches(model_path: str, sizes: list[int], frame: np.ndarray, repeats: int) -> dict:
    """What a batched worker would buy: one session, N frames per `run()`.

    The graph this loaded is recorded with the numbers. Without it a run could pair an
    fp32 camera table with an int8 batching table and nothing in the artifact would say
    so - which is exactly what happened once.
    """
    import hashlib

    import onnxruntime as ort

    from app.core.onnx_backend import letterbox

    session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name
    blob, _, _, _ = letterbox(frame)
    results: list[dict] = []
    for size in sizes:
        batch = np.repeat(blob, size, axis=0)
        session.run(None, {input_name: batch})  # warm-up
        timings = []
        for _ in range(repeats):
            started = time.perf_counter()
            session.run(None, {input_name: batch})
            timings.append((time.perf_counter() - started) * 1000)
        total = statistics.fmean(timings)
        results.append(
            {
                "batch_size": size,
                "run_ms_mean": round(total, 1),
                "ms_per_frame": round(total / size, 1),
                "frames_per_second": round(1000 / (total / size), 2),
            }
        )
    return {
        "model_path": str(model_path),
        "model_filename": Path(model_path).name,
        "model_sha256": hashlib.sha256(Path(model_path).read_bytes()).hexdigest(),
        "results": results,
    }


async def main_async(args: argparse.Namespace) -> int:
    from app.core.config import settings

    # Keep the run out of the repository: no evidence frames, no database.
    settings.FRAMES_DIR = tempfile.mkdtemp(prefix="mantik-bench-frames-")
    settings.PPE_MODEL_PATH = str(Path(args.model).resolve())
    settings.PPE_MODEL_BACKEND = args.backend
    if args.onnx_classes:
        settings.PPE_ONNX_CLASSES = args.onnx_classes

    from app.core.detector import PPEDetector

    detector = PPEDetector()
    identity = detector.model_identity

    frame = np.zeros((args.height, args.width, 3), dtype=np.uint8)
    latency = measure_latency(detector, frame, args.latency_samples)

    camera_runs = []
    for cameras in [int(value) for value in args.cameras.split(",") if value.strip()]:
        run = await measure_cameras(
            detector,
            cameras=cameras,
            seconds=args.seconds,
            source_fps=args.source_fps,
            width=args.width,
            height=args.height,
            warmup_seconds=args.warmup,
        )
        camera_runs.append(run)
        print(
            f"{cameras} camera(s): aggregate {run['aggregate_fps']} fps, "
            f"per camera {run['per_camera_fps']}, dropped {run['frames_dropped']}",
            flush=True,
        )

    batching = (
        measure_batches(args.batch_model, [int(v) for v in args.batch_sizes.split(",")], frame, 5)
        if args.batch_model
        else None
    )

    report = {
        "label": args.label,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "command": " ".join([Path(sys.argv[0]).name, *sys.argv[1:]]),
        "machine": machine_report(),
        "model": identity,
        "source": {
            "frame_width": args.width,
            "frame_height": args.height,
            "source_fps_per_camera": args.source_fps,
            "cameras": args.cameras,
            "seconds_per_run": args.seconds,
        },
        "latency": latency,
        "camera_runs": camera_runs,
        "batching": batching,
    }
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2) + "\n")
        print(f"wrote {out}")
    print(json.dumps({k: report[k] for k in ("machine", "model")}, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="Path to the .pt or .onnx checkpoint")
    parser.add_argument("--backend", default="auto", choices=["auto", "torch", "onnx"])
    parser.add_argument("--onnx-classes", default="", help="PPE_ONNX_CLASSES for this graph")
    parser.add_argument("--cameras", default="1,2,4", help="Camera counts to measure")
    parser.add_argument("--seconds", type=float, default=20.0, help="Measured seconds per run")
    parser.add_argument("--warmup", type=float, default=3.0, help="Warm-up seconds per run")
    parser.add_argument(
        "--source-fps", type=float, default=25.0, help="Frame rate each camera offers"
    )
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--latency-samples", type=int, default=10)
    parser.add_argument(
        "--batch-model", default="", help="Dynamic-batch ONNX for the batching test"
    )
    parser.add_argument("--batch-sizes", default="1,2,4")
    parser.add_argument("--json-out", default="")
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
