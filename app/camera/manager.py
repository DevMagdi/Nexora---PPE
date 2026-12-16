from __future__ import annotations

import asyncio
import contextlib
import os
import time
import uuid
from dataclasses import dataclass, field

import cv2

from app.alerts.base import AlertHandler
from app.alerts.dispatcher import AlertDispatcher
from app.alerts.email_handler import EmailHandler
from app.alerts.webhook_handler import SlackWebhookHandler, WebhookHandler
from app.camera.credential_store import CredentialError, effective_source_uri
from app.camera.http_client import SourceError
from app.camera.source import CameraSource
from app.camera.source_security import validate_camera_source
from app.core.config import settings
from app.core.detector import PPEDetector
from app.core.frame_annotator import annotate_frame, fit_letterbox
from app.core.inference_queue import InferenceQueue
from app.core.logging import get_logger
from app.core.postprocess import resolve_ppe_conflicts
from app.core.ppe import canonical_class_name, display_classes, sanitize_enabled_classes
from app.core.violation_checker import ViolationChecker, apply_persist_floor
from app.core.zones import Zone, apply_zones, normalize_polygon
from app.db.repository import record_alert_log, save_violation

logger = get_logger(__name__)


@dataclass
class _CameraEntry:
    camera_id: int
    source: CameraSource
    enabled_classes: list[str] = field(default_factory=list)
    task: asyncio.Task | None = None
    latest_frame: bytes | None = None
    frame_seq: int = 0
    last_frame_at: float = 0.0
    first_frame_ready: asyncio.Event = field(default_factory=asyncio.Event)
    reconnect_attempts: int = 0
    recovery_attempts: int = 0
    consecutive_read_failures: int = 0
    last_read_warning_at: float = 0.0
    latest_counts: dict = field(default_factory=dict)
    # Work/ignore zones for this camera, loaded when the worker starts, plus the mode a
    # camera falls back to when it has no work zone ("silent" or "whole_frame").
    zones: list = field(default_factory=list)
    # Default preserves the behaviour that existed before zones: a camera with no zone
    # alerts on the whole frame. Only a camera whose stored mode says "silent" is quiet.
    zone_mode: str = "whole_frame"
    alert_sent_until: float = 0.0
    last_det_log: float = 0.0
    last_inference_ms: float = 0.0
    last_processing_ms: float = 0.0
    # Smoothed interval between processed frames, used for the staleness threshold.
    frame_interval_seconds: float = 0.0


class CameraManager:
    def __init__(self, detector: PPEDetector) -> None:
        self.detector = detector
        # One worker for the one shared model: cameras queue here instead of each
        # thread piling onto the detector lock.
        self._inference = InferenceQueue(detector.detect)

        self._entries: dict[int, _CameraEntry] = {}
        self._states: dict[int, tuple[str, str | None]] = {}
        self._ws_subscribers: dict[int, list[asyncio.Queue]] = {}
        self._cleanup_task: asyncio.Task | None = None
        self._locks: dict[int, asyncio.Lock] = {}

        self._checker = ViolationChecker(
            cooldown_seconds=settings.ALERT_COOLDOWN_SECONDS,
            persist_seconds=apply_persist_floor(
                settings.VIOLATION_PERSIST_SECONDS,
                settings.VIOLATION_PERSIST_FLOOR_SECONDS,
            ),
        )

        self._dispatcher = AlertDispatcher(self._build_alert_handlers())
        # Alerts leave the frame loop through this bounded queue: a slow mail server
        # must never hold up frame processing. When it is full the alert is dropped
        # and recorded instead of growing without limit.
        self._alert_queue: asyncio.Queue = asyncio.Queue(maxsize=settings.ALERT_QUEUE_MAX)
        self._alert_task: asyncio.Task | None = None
        self._accepting_alerts = True

    def _build_alert_handlers(self) -> list[AlertHandler]:
        handlers: list[AlertHandler] = []
        if settings.SENDER_EMAIL and settings.RECEIVER_EMAIL and settings.EMAIL_PASSWORD:
            handlers.append(EmailHandler())
        if settings.SLACK_WEBHOOK_URL:
            handlers.append(
                SlackWebhookHandler(
                    settings.SLACK_WEBHOOK_URL,
                    timeout=settings.WEBHOOK_TIMEOUT_SECONDS,
                )
            )
        if settings.WEBHOOK_URL:
            handlers.append(
                WebhookHandler(
                    settings.WEBHOOK_URL,
                    timeout=settings.WEBHOOK_TIMEOUT_SECONDS,
                )
            )
        return handlers

    def _get_lock(self, camera_id: int) -> asyncio.Lock:
        if camera_id not in self._locks:
            self._locks[camera_id] = asyncio.Lock()
        return self._locks[camera_id]

    async def start(self) -> None:
        try:
            from sqlalchemy import select

            from app.db.models import Camera, CameraZone
            from app.db.session import AsyncSessionLocal

            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    select(Camera).where(Camera.is_active == True)  # noqa: E712
                )
                cameras = result.scalars().all()
                zone_result = await session.execute(
                    select(CameraZone).where(CameraZone.is_enabled == True)  # noqa: E712
                )
                zones_by_camera: dict[int, list] = {}
                for row in zone_result.scalars().all():
                    zones_by_camera.setdefault(row.camera_id, []).append(
                        Zone(kind=row.kind, polygon=normalize_polygon(row.polygon))
                    )
        except Exception as exc:
            logger.warning("Could not load active cameras from DB: %s", exc)
            cameras = []
            zones_by_camera = {}

        for cam in cameras:
            try:
                opened = await self._launch_camera(
                    cam.id,
                    cam.source_type,
                    effective_source_uri(cam),
                    cam.enabled_classes,
                    **({"auth_mode": cam.auth_mode} if cam.auth_mode != "basic" else {}),
                    zones=zones_by_camera.get(cam.id, []),
                    zone_mode=getattr(cam, "zone_mode", "whole_frame"),
                )
                if not opened:
                    await self._record_camera_error(cam.id, self.get_last_error(cam.id))
            except Exception as exc:
                if isinstance(exc, CredentialError):
                    # The row is intact but this process cannot read it. Say so plainly:
                    # the fix is the key, not the camera.
                    message = (
                        "بيانات اعتماد الكاميرا غير قابلة للفك؛ تحقق من CAMERA_CREDENTIAL_KEY "
                        "على الخادم ثم أعد التشغيل."
                    )
                else:
                    message = (
                        self.get_last_error(cam.id)
                        or "تعذّرت استعادة المصدر؛ راجع نوعه وسياسة التشغيل."
                    )
                self._states[cam.id] = ("error", message)
                # Same rule as the processing loop: a technical failure is recorded,
                # not turned into "the operator switched this camera off".
                await self._record_camera_error(cam.id, message)
                logger.warning(
                    "Failed to restore camera %d on startup (%s)", cam.id, type(exc).__name__
                )

        self._cleanup_task = asyncio.create_task(self._cleanup_loop(), name="frame-cleanup")

    async def stop(self) -> None:
        # Nothing new may be queued from here on; whatever is already queued gets a
        # bounded chance to finish, so a shutdown does not silently lose alerts.
        self._accepting_alerts = False
        if self._cleanup_task:
            self._cleanup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._cleanup_task
            self._cleanup_task = None

        for entry in list(self._entries.values()):
            if entry.task:
                entry.task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await entry.task
            await entry.source.release()
        self._entries.clear()
        await self._drain_alerts()
        if self._alert_task is not None:
            self._alert_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._alert_task
            self._alert_task = None
        self._inference.shutdown()
        from app.alerts.webhook_handler import aclose_shared_client

        await aclose_shared_client()

    # ------------------------------------------------------------------
    # Source building & validation
    # ------------------------------------------------------------------

    def _build_source(
        self, source_type: str, source_uri: str, auth_mode: str = "basic"
    ) -> CameraSource:
        index = int(source_uri) if source_type == "usb" else None
        validated = validate_camera_source(source_type, source_uri, device_index=index)
        if source_type in {"rtsp", "rtsps"}:
            from app.camera.rtsp_source import RTSPSource

            return RTSPSource(validated)
        if source_type == "file":
            from app.camera.file_source import FileSource

            return FileSource(validated)
        if source_type == "http_mjpeg":
            from app.camera.mjpeg_source import MJPEGSource

            return MJPEGSource(validated, auth_mode)
        if source_type == "hls":
            from app.camera.hls_source import HLSSource

            return HLSSource(validated, auth_mode)
        if source_type == "usb":
            from app.camera.usb_source import USBSource

            return USBSource(index)
        raise ValueError("Unknown camera source type")

    def get_connection_status(self, camera_id: int) -> str:
        return self._states.get(camera_id, ("stopped", None))[0]

    def get_last_error(self, camera_id: int) -> str | None:
        return self._states.get(camera_id, ("stopped", None))[1]

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def _launch_camera(
        self,
        camera_id: int,
        source_type: str,
        source_uri: str,
        enabled_classes: list[str] | None = None,
        *,
        auth_mode: str = "basic",
        zones: list | None = None,
        zone_mode: str = "whole_frame",
    ) -> bool:
        async with self._get_lock(camera_id):
            if (
                camera_id in self._entries
                and self._entries[camera_id].task
                and not self._entries[camera_id].task.done()
            ):
                logger.warning("Camera %d already running", camera_id)
                return False

            self._states[camera_id] = ("starting", None)
            try:
                source = self._build_source(
                    source_type,
                    source_uri,
                    **({"auth_mode": auth_mode} if auth_mode != "basic" else {}),
                )
            except ValueError:
                self._states[camera_id] = (
                    "error",
                    "مصدر الكاميرا مرفوض؛ راجع النوع وسياسة المصادر على الخادم.",
                )
                raise
            logger.info(
                "Opening industrial camera source (camera_id=%d source_type=%s)",
                camera_id,
                source_type,
            )
            try:
                connected = await source.connect()
            except asyncio.CancelledError:
                # An aborted start request can leave a native open running. The
                # source lock makes this wait for that open before releasing it.
                with contextlib.suppress(Exception):
                    await source.release()
                raise
            except Exception as exc:
                logger.error(
                    "Camera source failed to open (camera_id=%d error_type=%s)",
                    camera_id,
                    type(exc).__name__,
                )
                with contextlib.suppress(Exception):
                    await source.release()
                message = (
                    str(exc)
                    if isinstance(exc, SourceError)
                    else "تعذّر فتح المصدر؛ راجع العنوان والمصادقة والصلاحيات وسياسة الشبكة."
                )
                self._states[camera_id] = ("error", message)
                raise ValueError(message) from None
            if not connected:
                logger.error(
                    "Camera source did not open (camera_id=%d source_type=%s)",
                    camera_id,
                    source_type,
                )
                with contextlib.suppress(Exception):
                    await source.release()
                self._states[camera_id] = (
                    "error",
                    "تعذّر فتح المصدر؛ راجع الجهاز والعنوان وبيانات المصادقة.",
                )
                return False

            entry = _CameraEntry(
                camera_id=camera_id,
                source=source,
                enabled_classes=sanitize_enabled_classes(enabled_classes),
                zones=list(zones or []),
                zone_mode=zone_mode,
            )
            self._entries[camera_id] = entry
            entry.task = asyncio.create_task(self._process_loop(entry), name=f"camera-{camera_id}")
            logger.info(
                "Camera %d processing started (enabled_classes=%s)",
                camera_id,
                entry.enabled_classes,
            )
            return True

    async def _wait_for_first_frame(self, entry: _CameraEntry) -> bool:
        if entry.first_frame_ready.is_set():
            return (
                self.is_running(entry.camera_id)
                or self.get_connection_status(entry.camera_id) == "completed"
            )
        if entry.task is None or entry.task.done():
            return False

        frame_waiter = asyncio.create_task(entry.first_frame_ready.wait())
        try:
            await asyncio.wait(
                {frame_waiter, entry.task},
                timeout=settings.CAMERA_FIRST_FRAME_TIMEOUT_SECONDS,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            if not frame_waiter.done():
                frame_waiter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await frame_waiter
        return entry.first_frame_ready.is_set() and (
            self.is_running(entry.camera_id)
            or self.get_connection_status(entry.camera_id) == "completed"
        )

    async def start_camera(
        self,
        camera_id: int,
        source_type: str,
        source_uri: str,
        enabled_classes: list[str] | None = None,
        *,
        auth_mode: str = "basic",
        zones: list | None = None,
        zone_mode: str = "whole_frame",
    ) -> bool:
        existing = self._entries.get(camera_id)
        if existing and existing.task and not existing.task.done():
            if self.is_running(camera_id):
                logger.info("Camera %d is already streaming", camera_id)
                return True
            if await self._wait_for_first_frame(existing):
                return True
            logger.warning("Restarting camera %d because no fresh frame is available", camera_id)
            await self.stop_camera(camera_id)

        if not await self._launch_camera(
            camera_id,
            source_type,
            source_uri,
            enabled_classes,
            **({"auth_mode": auth_mode} if auth_mode != "basic" else {}),
            zones=zones,
            zone_mode=zone_mode,
        ):
            return False

        entry = self._entries.get(camera_id)
        if entry is None or not await self._wait_for_first_frame(entry):
            logger.error(
                "Camera %d opened but produced no usable frame within %.1f seconds",
                camera_id,
                settings.CAMERA_FIRST_FRAME_TIMEOUT_SECONDS,
            )
            message = (
                (
                    self.get_last_error(camera_id)
                    if self.get_connection_status(camera_id) == "error"
                    else None
                )
                or "فُتح المصدر لكن لم يصل إطار فيديو في المهلة المحددة؛ راجع العنوان والمصادقة وتوفّر الفيديو."
            )
            await self.stop_camera(camera_id)
            self._states[camera_id] = ("error", message)
            raise ValueError(message)

        logger.info("Camera %d is live and its first processed frame is ready", camera_id)
        return True

    async def stop_camera(self, camera_id: int) -> bool:
        async with self._get_lock(camera_id):
            self._states[camera_id] = ("stopped", None)
            entry = self._entries.get(camera_id)
            if entry is None:
                return False

            if entry.task:
                entry.task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await entry.task

            await entry.source.release()
            self._entries.pop(camera_id, None)

            # reset checker state
            self._checker.reset(camera_id)

            logger.info("Camera %d stopped", camera_id)
            return True

    def update_enabled_classes(self, camera_id: int, enabled_classes: list[str] | None) -> None:
        entry = self._entries.get(camera_id)
        if not entry:
            return
        entry.enabled_classes = sanitize_enabled_classes(enabled_classes)
        self._checker.reset(camera_id)

    # ------------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------------

    @staticmethod
    def _filter_detections_for_display(enabled_classes: list[str], detections: list) -> list:
        allowed = display_classes(enabled_classes)
        return [d for d in detections if canonical_class_name(d.class_name) in allowed]

    @staticmethod
    def _compute_counts(detections: list) -> dict:
        keys = {
            "Person": "person",
            "Hardhat": "hardhat",
            "NO-Hardhat": "no_hardhat",
            "Safety Vest": "vest",
            "NO-Safety Vest": "no_vest",
            "Gloves": "gloves",
            "NO-Gloves": "no_gloves",
            "Safety Boots": "boots",
            "NO-Boot": "no_boot",
            "Goggles": "goggles",
            "NO-Goggles": "no_goggles",
        }
        counts = dict.fromkeys(keys.values(), 0)
        for detection in detections:
            key = keys.get(canonical_class_name(detection.class_name))
            if key:
                counts[key] += 1
        counts["total"] = sum(counts.values())
        return counts

    @staticmethod
    def _stats_lines(counts: dict) -> list[str]:
        return [
            f"People: {counts.get('person', 0)}",
            f"Hardhats: {counts.get('hardhat', 0)} | NO-Hardhat: {counts.get('no_hardhat', 0)}",
            f"Safety Vests: {counts.get('vest', 0)} | NO-Vest: {counts.get('no_vest', 0)}",
            f"NO-Gloves: {counts.get('no_gloves', 0)} | NO-Boot: {counts.get('no_boot', 0)}",
            f"NO-Goggles: {counts.get('no_goggles', 0)}",
        ]

    async def _save_violation_frame(
        self, loop: asyncio.AbstractEventLoop, camera_id: int, frame
    ) -> str:
        frame_dir = os.path.join(settings.FRAMES_DIR, f"camera_{camera_id}")
        os.makedirs(frame_dir, exist_ok=True)
        fname = f"violation_{int(time.time())}_{uuid.uuid4().hex[:8]}.jpg"
        abs_path = os.path.join(frame_dir, fname)
        written = await loop.run_in_executor(None, cv2.imwrite, abs_path, frame)
        if not written:
            raise RuntimeError("Could not write the industrial violation evidence frame")
        return f"camera_{camera_id}/{fname}".replace("\\", "/")

    async def _handle_violations(self, entry: _CameraEntry, violations: list, frame) -> None:
        if not violations:
            return

        loop = asyncio.get_running_loop()
        rel_path = await self._save_violation_frame(loop, entry.camera_id, frame)
        entry.alert_sent_until = time.time() + settings.ALERT_DISPLAY_SECONDS

        for violation in violations:
            violation.frame_path = rel_path

            violation_id = await save_violation(violation)
            violation.violation_id = violation_id
            await record_alert_log(
                violation_id=violation_id,
                handler_type="db",
                success=violation_id is not None,
                error_msg=None if violation_id is not None else "Failed to persist violation row",
            )

            await self._enqueue_alert(violation)

    async def _recover_source(self, entry: _CameraEntry, message: str) -> bool:
        """Reopen a source that outlived the fast reconnect budget.

        Runs until the source answers again or the camera is stopped, waiting longer
        after each failure up to ``CAMERA_RECOVERY_BACKOFF_MAX_SECONDS``. A network
        outage must not end the processing loop: once it ends, nothing restarts the
        camera and it stays dead until an operator restarts the service.
        """
        camera_id = entry.camera_id
        if not getattr(entry.source, "reconnect_allowed", True):
            self._states[camera_id] = ("error", message)
            return False

        # A configured zero delay must not turn the recovery loop into a busy spin.
        delay = max(settings.CAMERA_RECONNECT_DELAY_SECONDS, 0.05)
        while True:
            entry.recovery_attempts += 1
            attempt = entry.recovery_attempts
            self._states[camera_id] = ("retrying", message)
            await asyncio.sleep(delay)
            try:
                connected = await entry.source.connect()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                connected = False
                logger.warning(
                    "Camera %d recovery attempt %d failed (%s)",
                    camera_id,
                    attempt,
                    type(exc).__name__,
                )
                if isinstance(exc, SourceError):
                    message = str(exc)
                with contextlib.suppress(Exception):
                    await entry.source.release()
            if connected:
                logger.info(
                    "Camera %d source reopened after %d recovery attempt(s)", camera_id, attempt
                )
                return True
            await self._broadcast(camera_id, {"source_status": "retrying"})
            delay = min(delay * 2, settings.CAMERA_RECOVERY_BACKOFF_MAX_SECONDS)

    def _ensure_alert_worker(self) -> None:
        if self._alert_task is None or self._alert_task.done():
            self._alert_task = asyncio.create_task(self._alert_worker(), name="alert-dispatch")

    async def _drain_alerts(self) -> None:
        """Give queued alerts a bounded chance to be sent before the worker stops."""
        if self._alert_task is None or self._alert_task.done():
            return
        if self._alert_queue.empty():
            return
        timeout = settings.ALERT_SHUTDOWN_DRAIN_SECONDS
        pending = self._alert_queue.qsize()
        if timeout <= 0:
            logger.warning("Shutdown: dropping %d queued alert(s) (drain disabled)", pending)
            return
        try:
            await asyncio.wait_for(self._alert_queue.join(), timeout=timeout)
            logger.info("Shutdown: %d queued alert(s) finished sending", pending)
        except TimeoutError:
            logger.warning(
                "Shutdown: %d queued alert(s) still pending after %.1fs; dropping them",
                self._alert_queue.qsize(),
                timeout,
            )

    async def _enqueue_alert(self, violation) -> None:
        if not self._accepting_alerts:
            logger.warning(
                "Shutting down; not queueing alert for violation %s",
                getattr(violation, "violation_id", None),
            )
            return
        self._ensure_alert_worker()
        try:
            self._alert_queue.put_nowait(violation)
        except asyncio.QueueFull:
            logger.warning(
                "Alert queue is full (%d); dropping dispatch for violation %s",
                self._alert_queue.maxsize,
                getattr(violation, "violation_id", None),
            )
            await record_alert_log(
                violation_id=getattr(violation, "violation_id", None),
                handler_type="queue",
                success=False,
                error_msg="Alert queue full; dispatch dropped",
            )

    async def _alert_worker(self) -> None:
        """Send alerts off the frame loop, one at a time, until the manager stops."""
        while True:
            violation = await self._alert_queue.get()
            try:
                await self._dispatcher.dispatch(violation)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # a handler failure must not kill the worker
                logger.warning("Alert dispatch failed (%s)", type(exc).__name__)
            finally:
                self._alert_queue.task_done()

    async def _process_loop(self, entry: _CameraEntry) -> None:
        camera_id = entry.camera_id

        detector = self.detector
        checker = self._checker

        cancelled = False
        try:
            while True:
                cycle_started = time.perf_counter()
                try:
                    frame = await entry.source.read_frame()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Camera %d read failed (%s)", camera_id, type(exc).__name__)
                    if isinstance(exc, SourceError):
                        self._states[camera_id] = ("retrying", str(exc))
                    frame = None
                if frame is None:
                    if getattr(entry.source, "exhausted", False):
                        self._states[camera_id] = ("completed", None)
                        await self._broadcast(camera_id, {"source_status": "completed"})
                        logger.info("Camera %d video processing completed", camera_id)
                        break
                    checker.reset(camera_id)
                    # Never serve an old image/counts as a fresh live feed during retries.
                    entry.latest_frame, entry.latest_counts, entry.last_frame_at = None, {}, 0.0
                    entry.first_frame_ready.clear()
                    entry.consecutive_read_failures += 1
                    if entry.consecutive_read_failures == 1:
                        await self._broadcast(camera_id, {"source_status": "retrying"})
                    message = (
                        self.get_last_error(camera_id)
                        or "انقطع إدخال الفيديو؛ تجري محاولة اتصال محدودة."
                    )
                    self._states[camera_id] = ("retrying", message)
                    if entry.consecutive_read_failures >= settings.CAMERA_MAX_READ_FAILURES:
                        connected = False
                        if getattr(entry.source, "reconnect_allowed", True):
                            await entry.source.release()
                            while entry.reconnect_attempts < settings.CAMERA_RECONNECT_ATTEMPTS:
                                entry.reconnect_attempts += 1
                                await asyncio.sleep(settings.CAMERA_RECONNECT_DELAY_SECONDS)
                                try:
                                    connected = await entry.source.connect()
                                except asyncio.CancelledError:
                                    raise
                                except Exception as exc:
                                    logger.warning(
                                        "Camera %d reconnect failed (%s)",
                                        camera_id,
                                        type(exc).__name__,
                                    )
                                    if isinstance(exc, SourceError):
                                        message = str(exc)
                                    with contextlib.suppress(Exception):
                                        await entry.source.release()
                                if connected:
                                    break
                        if not connected:
                            # The fast retries are spent. Keep trying in the background
                            # instead of ending the loop: a camera that ends here never
                            # comes back, because nothing restarts it.
                            connected = await self._recover_source(entry, message)
                            if not connected:
                                break
                        entry.consecutive_read_failures = 0
                    await asyncio.sleep(settings.FRAME_READ_RETRY_DELAY_SECONDS)
                    continue

                self._states[camera_id] = ("running", None)
                if (
                    entry.consecutive_read_failures
                    or entry.reconnect_attempts
                    or entry.recovery_attempts
                ):
                    if entry.consecutive_read_failures:
                        logger.info(
                            "Camera %d recovered frame input after %d failed read(s)",
                            camera_id,
                            entry.consecutive_read_failures,
                        )
                    if entry.reconnect_attempts:
                        logger.info(
                            "Camera %d delivered a frame again; %d reconnect attempt(s) released",
                            camera_id,
                            entry.reconnect_attempts,
                        )
                    if entry.recovery_attempts:
                        logger.info(
                            "Camera %d recovered after %d background attempt(s)",
                            camera_id,
                            entry.recovery_attempts,
                        )
                    # A delivered frame proves the source works again, so a later outage
                    # starts from a fresh reconnect budget instead of an exhausted one.
                    entry.consecutive_read_failures = 0
                    entry.reconnect_attempts = 0
                    entry.recovery_attempts = 0

                inference_started = time.perf_counter()
                detections = await self._inference.run(camera_id, frame)
                if detections is None:
                    # This camera still has a frame in flight; the newer frame is dropped
                    # on purpose so the model stays with the frame it already accepted.
                    await asyncio.sleep(0)
                    continue
                detections = resolve_ppe_conflicts(detections)
                # Zone gate: a negative class only counts when its person stands inside a
                # work zone and outside every ignore zone. A camera with no zone follows
                # its own mode, so a grandfathered camera keeps alerting everywhere.
                detections = apply_zones(
                    detections,
                    entry.zones,
                    frame.shape[1],
                    frame.shape[0],
                    entry.zone_mode,
                )
                entry.last_inference_ms = (time.perf_counter() - inference_started) * 1000
                display_detections = self._filter_detections_for_display(
                    entry.enabled_classes, detections
                )
                entry.latest_counts = self._compute_counts(display_detections)

                supported = getattr(detector, "supported_negative_rules", None)
                if not isinstance(supported, frozenset):
                    supported = None  # Explicit detector doubles may not have checkpoint metadata.
                # Conflicts were resolved once above; every consumer below reuses that
                # result instead of resolving the same frame again.
                violations = checker.check(
                    camera_id,
                    detections,
                    enabled_classes=entry.enabled_classes,
                    supported_negative_rules=supported,
                    already_resolved=True,
                )
                if violations:
                    evidence = annotate_frame(frame, display_detections, [], already_resolved=True)
                    try:
                        await self._handle_violations(entry, violations, evidence)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        # A full disk, a locked DB or a rejected frame write is not a
                        # reason to stop watching this camera for the rest of the
                        # deployment: record it and keep processing frames.
                        logger.error(
                            "Camera %d violation handling failed (%s); continuing",
                            camera_id,
                            type(exc).__name__,
                        )

                show_alert = time.time() < entry.alert_sent_until
                display_counts = self._compute_counts(display_detections)
                annotated = annotate_frame(
                    frame,
                    display_detections,
                    stats_lines=self._stats_lines(display_counts),
                    show_alert_sent=show_alert,
                    already_resolved=True,
                )
                # Letterbox, never stretch: the preview must keep the camera's geometry
                # so a box drawn on it means the same thing as on the saved evidence.
                preview = fit_letterbox(annotated, 640, 480)
                _, jpeg = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, 70])
                entry.latest_frame = jpeg.tobytes()
                previous_frame_at = entry.last_frame_at
                entry.frame_seq += 1
                entry.last_frame_at = time.monotonic()
                if previous_frame_at:
                    delta = entry.last_frame_at - previous_frame_at
                    # exponential smoothing: one slow frame must not hide a dead camera
                    entry.frame_interval_seconds = (
                        delta
                        if entry.frame_interval_seconds <= 0
                        else 0.8 * entry.frame_interval_seconds + 0.2 * delta
                    )
                if not entry.first_frame_ready.is_set():
                    entry.first_frame_ready.set()
                    height, width = frame.shape[:2]
                    logger.info(
                        "Camera %d first processed frame ready (%dx%d)",
                        camera_id,
                        width,
                        height,
                    )

                await self._broadcast(camera_id, entry.latest_counts)
                entry.last_processing_ms = (time.perf_counter() - cycle_started) * 1000

                now_ts = time.time()
                if now_ts - entry.last_det_log >= 5:
                    entry.last_det_log = now_ts
                    sample = [
                        (
                            d.class_name,
                            round(d.confidence, 2),
                            d.source,
                            (d.x1, d.y1, d.x2, d.y2),
                        )
                        for d in detections[:12]
                    ]
                    logger.info(
                        "cam=%d dets=%s inference_ms=%.1f cycle_ms=%.1f",
                        camera_id,
                        sample,
                        entry.last_inference_ms,
                        entry.last_processing_ms,
                    )

                await asyncio.sleep(0)

        except asyncio.CancelledError:
            cancelled = True
        except Exception as exc:
            self._states[camera_id] = (
                "error",
                "توقّفت معالجة الكاميرا؛ راجع المصدر وسجل التشغيل الآمن.",
            )
            logger.error("Camera %d processing failed (%s)", camera_id, type(exc).__name__)
        finally:
            checker.reset(camera_id)
            with contextlib.suppress(Exception):
                await entry.source.release()
            if not cancelled:
                error = self.get_last_error(camera_id)
                if error:
                    await self._broadcast(camera_id, {"source_status": "error"})
                    entry.latest_frame, entry.latest_counts, entry.last_frame_at = None, {}, 0.0
                    # An error is a technical state, not the operator's decision. Marking
                    # the camera inactive here used to mean a transient fault kept it off
                    # after the next restart, because startup only restores active rows.
                    await self._record_camera_error(camera_id, error)
                else:
                    await self._mark_inactive(camera_id)

    @staticmethod
    async def _record_camera_error(camera_id: int, last_error: str | None) -> None:
        """Persist the technical error without touching the operator's intent."""
        from app.db.models import Camera
        from app.db.session import AsyncSessionLocal

        try:
            async with AsyncSessionLocal() as session:
                camera = await session.get(Camera, camera_id)
                if camera:
                    camera.last_error = last_error
                    await session.commit()
        except Exception:
            logger.warning("Could not record the error for camera %d", camera_id)

    @staticmethod
    async def _mark_inactive(camera_id: int, last_error: str | None = None) -> None:
        from app.db.models import Camera
        from app.db.session import AsyncSessionLocal

        try:
            async with AsyncSessionLocal() as session:
                camera = await session.get(Camera, camera_id)
                if camera:
                    camera.is_active = False
                    camera.last_error = last_error
                    await session.commit()
        except Exception:
            logger.warning("Could not mark completed camera %d inactive", camera_id)

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    async def _cleanup_loop(self) -> None:
        while True:
            try:
                await self._cleanup_old_frames()
            except Exception as exc:
                logger.warning("Frame cleanup cycle failed: %s", exc)
            await asyncio.sleep(settings.FRAME_CLEANUP_INTERVAL_HOURS * 3600)

    async def _cleanup_old_frames(self) -> None:
        if settings.MAX_FRAME_AGE_DAYS <= 0:
            return
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._delete_old_frames_sync)

    @staticmethod
    def _delete_old_frames_sync() -> None:
        cutoff = time.time() - (settings.MAX_FRAME_AGE_DAYS * 86400)
        removed = 0
        for root, _dirs, files in os.walk(settings.FRAMES_DIR):
            for fname in files:
                if not fname.lower().endswith((".jpg", ".jpeg", ".png")):
                    continue
                fpath = os.path.join(root, fname)
                try:
                    if os.path.getmtime(fpath) < cutoff:
                        os.remove(fpath)
                        removed += 1
                except OSError:
                    continue
        if removed:
            logger.info("Frame cleanup: removed %d old violation frame(s)", removed)

    # ------------------------------------------------------------------
    # WebSocket & Stream helpers
    # ------------------------------------------------------------------

    async def _broadcast(self, camera_id: int, data: dict) -> None:
        queues = self._ws_subscribers.get(camera_id, [])
        for q in list(queues):
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(data)

    def subscribe(self, camera_id: int) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=10)
        self._ws_subscribers.setdefault(camera_id, []).append(q)
        return q

    def unsubscribe(self, camera_id: int, q: asyncio.Queue) -> None:
        subs = self._ws_subscribers.get(camera_id, [])
        if q in subs:
            subs.remove(q)

    def get_latest_frame(self, camera_id: int) -> bytes | None:
        entry = self._entries.get(camera_id)
        return entry.latest_frame if entry else None

    def get_latest_frame_with_seq(self, camera_id: int) -> tuple[bytes | None, int]:
        entry = self._entries.get(camera_id)
        if entry is None:
            return None, 0
        return entry.latest_frame, entry.frame_seq

    def get_latest_counts(self, camera_id: int) -> dict | None:
        entry = self._entries.get(camera_id)
        return entry.latest_counts if entry and entry.latest_counts else None

    def is_running(self, camera_id: int) -> bool:
        entry = self._entries.get(camera_id)
        if entry is None or entry.task is None or entry.task.done() or entry.frame_seq == 0:
            return False
        return time.monotonic() - entry.last_frame_at < self._stale_after(entry)

    @staticmethod
    def _stale_after(entry: _CameraEntry) -> float:
        """How long without a frame still counts as running for this camera.

        A fixed 15s threshold called a camera processing one frame every 20s "not
        running" even though it was delivering frames on time, which is exactly how a
        slow or heavily loaded site looks. The threshold follows the camera's own cadence,
        floored at the configured value and capped so a dead camera is still noticed.
        """
        base = settings.CAMERA_FRAME_STALE_SECONDS
        interval = getattr(entry, "frame_interval_seconds", 0.0)
        if interval <= 0:
            return base
        return min(settings.CAMERA_FRAME_STALE_CAP_SECONDS, max(base, 3 * interval))

    def active_count(self) -> int:
        return sum(1 for cid in self._entries if self.is_running(cid))

    def health_snapshot(self) -> dict:
        """Enough for a readiness probe: are the workers up and are frames moving?

        Deliberately free of camera names, URLs and error text.
        """
        entries = list(self._entries.values())
        running = sum(1 for cid in self._entries if self.is_running(cid))
        tasks_alive = sum(1 for e in entries if e.task is not None and not e.task.done())
        return {
            "workers": len(entries),
            "worker_tasks_alive": tasks_alive,
            "cameras_running": running,
            "alert_worker": self._alert_task is not None and not self._alert_task.done(),
            "alert_queue_depth": self._alert_queue.qsize(),
            "degraded": len(entries) > 0 and running == 0,
        }

    def counts_snapshot(self) -> dict[str, dict]:
        return {
            str(cid): entry.latest_counts
            for cid, entry in self._entries.items()
            if self.is_running(cid)
        }
