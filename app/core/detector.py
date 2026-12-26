from __future__ import annotations

import functools
import importlib.util
import math
import sys
import threading
import time
from dataclasses import dataclass

import numpy as np

from app.core.config import settings
from app.core.logging import get_logger
from app.core.model_policy import (
    MODEL_POLICY_STATEMENT,
    Checkpoint,
    resolve_backend,
    sha256_file,
    validate_model_path,
)
from app.core.postprocess import resolve_ppe_conflicts
from app.core.ppe import (
    DANGER_BGR as DANGER_BGR,
)
from app.core.ppe import (
    GOLD_BGR as GOLD_BGR,
)
from app.core.ppe import (
    TEXT_BGR as TEXT_BGR,
)
from app.core.ppe import (
    canonical_class_name,
    capability_report,
    is_ignored_model_class,
    is_negative_class,
    supported_negative_rules,
)

logger = get_logger(__name__)


class DetectionUnavailable(RuntimeError):
    """No inference stack on this deployment: the model cannot be built at all.

    A web process installs the application runtime without torch, ultralytics or
    onnxruntime (requirements/web.txt). Asking it to detect is a deployment question, not
    a server fault, so the routes answer it with a sentence instead of an ImportError
    traceback that reads like a crash.
    """


@dataclass
class Detection:
    class_id: int
    class_name: str
    confidence: float
    x1: int
    y1: int
    x2: int
    y2: int
    color: tuple[int, int, int] = GOLD_BGR
    source: str = "model"
    person_index: int | None = None
    # Name of the work zone this negative detection was counted in, when zones are
    # in use. Carried through to the alert so it can name the area.
    zone: str | None = None
    # False when the camera gate is set to unanchored and no person box was found for this
    # detection, so the alert says the person could not be located instead of implying they
    # were inside a zone.
    anchored: bool = True


def require_model_file(model_path: str | None = None) -> Checkpoint:
    """Resolve the configured checkpoint, hash it once, and hold it to the pin.

    The hash is computed once here and carried forward: the startup path used to hash a
    multi-megabyte checkpoint twice, once for the pin check and once for the fingerprint.
    """
    try:
        path = validate_model_path(model_path or settings.PPE_MODEL_PATH)
    except ValueError as exc:
        if MODEL_POLICY_STATEMENT in str(exc):
            raise ValueError(MODEL_POLICY_STATEMENT) from exc
        raise
    if not path.is_file():
        raise FileNotFoundError(
            f"Required industrial weights are missing: {path}. Install the checkpoint as "
            f"{path.name} (or point PPE_MODEL_PATH at the local .pt/.onnx file you "
            "installed), then run `python -m app.model_check`. "
            "Inference is disabled; no fallback or automatic download is permitted."
        )
    size_bytes = path.stat().st_size
    if size_bytes == 0:
        raise RuntimeError(f"The checkpoint at {path} is empty; re-copy the complete artifact")
    actual = sha256_file(path)
    expected = settings.PPE_MODEL_SHA256.strip().lower()
    if expected and actual != expected:
        # A pin that does not match is a substituted or stale checkpoint. Refuse to serve
        # instead of warning: a site that starts with the wrong weights looks like it is
        # watching, and nothing in the API or the preview would say otherwise. The message
        # carries both hashes and the filename, so a wrong file is distinguishable from a
        # corrupt copy of the right one.
        raise RuntimeError(
            "Checkpoint SHA-256 verification failed; inference will not start. "
            f"PPE_MODEL_SHA256 expects {expected}; {path.name} at {path} is {actual} "
            f"({size_bytes} bytes). Either install the pinned artifact or set "
            "PPE_MODEL_SHA256 to the hash of the checkpoint you deliberately installed."
        )
    return Checkpoint(path=path, sha256=actual, size_bytes=size_bytes)


def validate_class_names(names: dict[int, str] | list[str]) -> dict[int, str]:
    items = names.items() if isinstance(names, dict) else enumerate(names)
    canonical: dict[int, str] = {}
    skipped: list[str] = []
    ignored: list[str] = []
    for class_id, name in items:
        normalized = canonical_class_name(name)
        if not normalized:
            (ignored if is_ignored_model_class(name) else skipped).append(str(name))
            continue
        if normalized in canonical.values():
            continue
        canonical[int(class_id)] = normalized

    if ignored:
        logger.info("Ignoring non-industrial checkpoint classes (Mask/NO-Mask): %s", ignored)
    if skipped:
        logger.warning("Ignoring unknown classes in checkpoint: %s", skipped)

    # Minimum contract of a serveable checkpoint, whichever backend loaded it and
    # whichever file it came from.
    required = {"Person", "Hardhat", "NO-Hardhat", "Safety Vest"}
    missing = required - set(canonical.values())
    if missing:
        raise RuntimeError(
            f"Checkpoint missing required classes: {sorted(missing)}. "
            f"Loaded: {sorted(set(canonical.values()))}"
        )

    loaded = set(canonical.values())

    # What these weights can and cannot do, computed from the names they emit. Logged once
    # at load so a site's startup log states which rules can never fire, instead of leaving
    # a zero on a dashboard to be misread as "no violations".
    report = capability_report(names)
    if report["dropped_classes"]:
        logger.info(
            "Dropped checkpoint classes the product does not speak: %s",
            sorted(report["dropped_classes"]),
        )
    if report["undeclared_classes"]:
        logger.warning(
            "Checkpoint classes that are neither a product class nor a declared drop: %s. "
            "If one of these is a PPE class under another name, add it to the alias table in "
            "app/core/ppe.py; until then it is invisible to display and alerts.",
            sorted(report["undeclared_classes"]),
        )
    for key in report["rules_that_cannot_alert"]:
        rule = report["rules"][key]
        logger.warning(
            "Rule %r cannot raise an alert with this checkpoint: it emits no %r class. "
            "The rule stays configurable and is reported as unsupported in /meta/system.",
            key,
            rule["negative_class"],
        )
    logger.info("Industrial classes loaded: %s", sorted(loaded))
    return canonical


class PPEDetector:
    """One shared, thread-safe detector for RTSP, images, video and camera workers."""

    # Set by __init__; the class default keeps `detect()` total for the tests and for
    # callers that build the object without going through the constructor.
    backend: str = "torch"
    # The names the checkpoint emits, before canonicalization. None means "not known",
    # which the capability report states rather than inventing a vocabulary.
    checkpoint_class_names: dict[int, str] | None = None

    def __init__(self) -> None:
        # require_model_file resolves PPE_MODEL_PATH, rejects any unified reference,
        # checks the file and enforces the optional SHA-256 pin.
        checkpoint = require_model_file()
        path = checkpoint.path
        self.checkpoint_path = path
        self.weights_fingerprint = {
            "filename": checkpoint.filename,
            "size_bytes": checkpoint.size_bytes,
            "sha256": checkpoint.sha256,
        }
        # The pin the process was held to, if any. Recorded so /meta/system can report
        # that the running weights are the pinned ones instead of leaving it in a log.
        self.pin_sha256 = settings.PPE_MODEL_SHA256.strip().lower()
        # Wall time of this detector's last `detect()` call, model only. An instance
        # attribute, not a class one: two detectors must not read each other's timing.
        # The per-camera number the manager reports comes from the queue, which measures
        # the call it made, so this is a diagnostic and not a shared channel.
        self.last_detect_ms = 0.0
        self.backend = self._select_backend(path)
        if self.backend == "onnx":
            self._init_onnx(path)
            return
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise DetectionUnavailable(
                "Detection is not enabled on this deployment: install "
                "requirements/onnx.txt or requirements/base.txt and set PPE_MODEL_PATH"
            ) from exc
        try:
            # The on-disk check above prevents ultralytics from downloading a different checkpoint.
            self.model = YOLO(str(path), task="detect")
        except Exception as exc:
            raise RuntimeError(
                f"Cannot load {path.name}; verify that the artifact is complete and compatible"
            ) from exc
        if getattr(self.model, "task", None) != "detect":
            raise RuntimeError("The approved checkpoint must be an object detection model")
        # The checkpoint's own names, kept beside the canonical map: the capability report
        # has to see what the export actually emits (25 classes for the shipped weights),
        # not the six canonical ones the loader keeps, or the dropped and undeclared sets
        # are always empty and the undeclared safety net can never fire.
        checkpoint_names = self._mapped_class_names(self.model.names)
        self.checkpoint_class_names = dict(checkpoint_names)
        self.class_names = validate_class_names(checkpoint_names)
        self.confidence = settings.DETECTION_CONFIDENCE
        self._lock = threading.Lock()
        logger.info(
            "Industrial detector ready: %s conf=%.2f", self.weights_fingerprint, self.confidence
        )

    @staticmethod
    def _select_backend(path) -> str:  # noqa: ANN001 - Path
        # auto follows the suffix; a forced `onnx` on a .pt is refused by name instead of
        # surfacing later as "install onnxruntime", which is not the mistake.
        return resolve_backend(settings.PPE_MODEL_BACKEND, path)

    def _init_onnx(self, path) -> None:  # noqa: ANN001 - Path
        """Load an ONNX export through onnxruntime (no torch, no ultralytics).

        int8 is not assumed to be faster: on the reference CPU in docs/THROUGHPUT.md the
        int8 export measured slower than fp32 (74.5 ms vs 53.9 ms per frame), so which
        export to serve is a measurement, not a default.
        """
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError(
                "Install the ONNX runtime with `pip install onnxruntime` to use an .onnx checkpoint"
            ) from exc
        from app.core.onnx_backend import check_class_map_width

        self.model = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        self._onnx_input = self.model.get_inputs()[0].name
        configured = settings.onnx_class_names
        # The graph says how many class columns it has; a map that disagrees would drop
        # detections without a trace, so the mismatch stops startup here.
        check_class_map_width(
            [configured[index] for index in sorted(configured)],
            self.model.get_outputs()[0].shape,
        )
        names = self._mapped_class_names(configured)
        self.checkpoint_class_names = dict(names)
        self.class_names = validate_class_names(names)
        self.confidence = settings.DETECTION_CONFIDENCE
        self._lock = threading.Lock()
        logger.info(
            "Industrial detector ready (onnx int8): %s conf=%.2f classes=%s",
            self.weights_fingerprint,
            self.confidence,
            self.class_names,
        )

    def _detect_onnx(self, frame: np.ndarray) -> list[Detection]:
        from app.core.onnx_backend import decode, letterbox

        blob, scale, left, top = letterbox(frame)
        height, width = frame.shape[:2]
        with self._lock:
            output = self.model.run(None, {self._onnx_input: blob})[0]
        rows = decode(
            output,
            self.class_names,
            self.confidence,
            scale,
            left,
            top,
            width,
            height,
        )
        detections: list[Detection] = []
        for class_id, name, conf, x1, y1, x2, y2 in rows:
            color = (
                DANGER_BGR
                if is_negative_class(name)
                else TEXT_BGR
                if name == "Person"
                else GOLD_BGR
            )
            detections.append(Detection(class_id, name, conf, x1, y1, x2, y2, color))
        return resolve_ppe_conflicts(detections, display_confidence=self.confidence)

    @staticmethod
    def _mapped_class_names(names: dict[int, str] | list[str]) -> dict[int, str]:
        """Apply PPE_MODEL_CLASS_MAP so a checkpoint may name its classes differently."""
        from app.core.ppe import class_key

        mapping = settings.model_class_map
        items = names.items() if isinstance(names, dict) else enumerate(names)
        if not mapping:
            return {class_id: str(name) for class_id, name in items}
        return {class_id: mapping.get(class_key(name), str(name)) for class_id, name in items}

    @property
    def supported_negative_rules(self) -> frozenset[str]:
        return supported_negative_rules(self.class_names)

    @property
    def model_identity(self) -> dict[str, object]:
        """What this process actually loaded, for the API instead of the startup log.

        The filename is the real one on disk (a swap to `best_int8.onnx` must not still
        report `ppe.pt`), the hash is the hash of those bytes, and `pin` says whether the
        running file was held to `PPE_MODEL_SHA256` - a mismatch never reaches this point
        because `require_model_file` refuses to construct the detector.
        """
        filename = str(self.weights_fingerprint["filename"])
        return {
            "loaded": True,
            "filename": filename,
            "path": self._display_path(),
            "sha256": self.weights_fingerprint["sha256"],
            "size_bytes": self.weights_fingerprint["size_bytes"],
            "backend": self.backend,
            "classes": {str(key): value for key, value in sorted(self.class_names.items())},
            "pin": {
                "configured": bool(self.pin_sha256),
                "sha256": self.pin_sha256 or None,
                "enforced": bool(self.pin_sha256),
                "matched": True if self.pin_sha256 else None,
            },
        }

    def _display_path(self) -> str:
        """How the checkpoint is named in the API: repo-relative, else the filename.

        An absolute path would put the server's filesystem layout into an authenticated
        response, which the previous constant never did. The filename is what an operator
        needs to confirm a swap; the configured path is already in the server's env.
        """
        from app.core.model_policy import REPO_ROOT

        try:
            return self.checkpoint_path.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            return self.checkpoint_path.name

    def detect(self, frame: np.ndarray) -> list[Detection]:
        if (
            not isinstance(frame, np.ndarray)
            or frame.ndim != 3
            or frame.shape[2] != 3
            or not frame.size
        ):
            raise ValueError("Expected a non-empty BGR image")
        started = time.perf_counter()
        try:
            return self._detect_inner(frame)
        finally:
            self.last_detect_ms = (time.perf_counter() - started) * 1000

    def _detect_inner(self, frame: np.ndarray) -> list[Detection]:
        if self.backend == "onnx":
            return self._detect_onnx(frame)

        height, width = frame.shape[:2]
        detections: list[Detection] = []
        with self._lock:
            results = self.model(frame, conf=self.confidence, verbose=False)
            for result in results:
                if result.boxes is None:
                    continue
                for box in result.boxes:
                    class_id = int(box.cls[0])
                    name = self.class_names.get(class_id)
                    conf = float(box.conf[0])
                    coords = [float(v) for v in box.xyxy[0]]
                    if not name or not math.isfinite(conf) or not self.confidence <= conf <= 1.0:
                        continue
                    if len(coords) != 4 or not all(math.isfinite(v) for v in coords):
                        continue
                    x1, y1, x2, y2 = coords
                    x1, x2 = max(0, min(width, int(x1))), max(0, min(width, int(x2)))
                    y1, y2 = max(0, min(height, int(y1))), max(0, min(height, int(y2)))
                    if x2 <= x1 or y2 <= y1:
                        continue
                    color = (
                        DANGER_BGR
                        if is_negative_class(name)
                        else TEXT_BGR
                        if name == "Person"
                        else GOLD_BGR
                    )
                    detections.append(Detection(class_id, name, conf, x1, y1, x2, y2, color))
        return resolve_ppe_conflicts(detections, display_confidence=self.confidence)


def _module_importable(name: str) -> bool:
    """Whether this process can import ``name``.

    ``find_spec`` answers for the import system and raises, rather than returning None, when
    the name is already in ``sys.modules`` as an object with no ``__spec__`` - which is exactly
    what a stub module looks like. An object in ``sys.modules`` is importable by definition:
    the import returns it. Everywhere else ``find_spec``'s answer stands, and a module that
    cannot be resolved is simply not installed.
    """
    if sys.modules.get(name) is not None:
        # An explicit None in sys.modules is the sentinel for a blocked import: importing the
        # name raises ImportError, so it is not available however find_spec answers.
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


@functools.lru_cache(maxsize=1)
def detection_availability() -> tuple[bool, str | None]:
    """Whether this process could build a detector at all, answered without building one.

    The console asks this on every page, so it must not import torch, read a checkpoint into
    memory or raise. It checks the two things a build needs - a checkpoint that resolves, and
    the runtime that checkpoint's backend imports - and returns the sentence to show when one
    is missing. Detection being unavailable is a state this deployment reports, not an error
    it throws: the console, the queue and the reports all work without it.

    Cached because resolving the checkpoint hashes it, and the answer cannot change inside a
    running process. Tests call ``detection_availability.cache_clear()``.
    """
    try:
        checkpoint = require_model_file()
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        return False, str(exc)
    try:
        backend = resolve_backend(settings.PPE_MODEL_BACKEND, checkpoint.path)
    except ValueError as exc:
        return False, str(exc)
    module = "onnxruntime" if backend == "onnx" else "ultralytics"
    if not _module_importable(module):
        return False, (
            f"Detection is not enabled on this deployment: it needs {module}, which is not "
            "installed. Install requirements/onnx.txt or requirements/base.txt and set "
            "PPE_MODEL_PATH."
        )
    return True, None


class DeferredDetector:
    """The detector, loaded the first time something actually asks it to detect.

    A free-tier host gives the process a few hundred megabytes; importing torch and loading
    the checkpoint at boot spends all of it before a single request arrives, so the whole
    console goes down for a feature most requests never touch. This stands in for the real
    detector: the process starts, the console and the permission screens work, and the model
    is built on the first call that needs it - and only then can a memory ceiling bite.
    """

    def __init__(self) -> None:
        self._detector = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._detector is not None

    def _load(self):
        with self._lock:
            if self._detector is None:
                self._detector = PPEDetector()
            return self._detector

    @property
    def model_identity(self):
        # Reporting the identity must not load the checkpoint: /meta/system is asked by the
        # console on every page, and it would pull the model in on the first visit.
        return self._detector.model_identity if self._detector is not None else None

    # Attributes a report reads to describe this deployment. They answer None instead of
    # loading the checkpoint: /meta/system and /meta/ppe-classes are asked by the console on
    # every page, and a report that cannot exist without the model would make the model
    # mandatory in order to say it is absent. Anything not listed here still loads on access,
    # so a real detection call keeps the same behaviour it always had.
    REPORTING_ATTRIBUTES = frozenset(
        {
            "backend",
            "checkpoint_class_names",
            "checkpoint_path",
            "class_names",
            "last_detect_ms",
            "model_identity",
            "pin_sha256",
            "weights_fingerprint",
        }
    )

    def __getattr__(self, name):
        # Startup wires the shared inference queue to ``detector.detect`` before a single
        # frame exists: CameraManager builds that queue in its constructor, and the whole
        # process used to die there on a deployment that installs the web profile. Answering
        # this one attribute with a callable keeps the process up - the console, the queue,
        # the reports and every read serve - and the refusal arrives on the call that
        # actually needed the model, carrying the same sentence the routes return.
        if name == "detect":
            return self._detect_when_loaded
        if name in DeferredDetector.REPORTING_ATTRIBUTES:
            return None
        return getattr(self._load(), name)

    @property
    def availability(self) -> tuple[bool, str | None]:
        """Whether a detector could be built here, without building one."""
        return detection_availability()

    def _detect_when_loaded(self, *args, **kwargs):
        return self._load().detect(*args, **kwargs)
