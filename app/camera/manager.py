from __future__ import annotations

import asyncio
import contextlib
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import cv2

from app.alerts.base import AlertHandler
from app.alerts.dispatcher import AlertDispatcher
from app.alerts.email_handler import EmailHandler
from app.alerts.outbox import AlertOutboxWorker
from app.alerts.reasons import EVIDENCE_NOT_SAVED, PERSIST_FAILED
from app.alerts.telegram_handler import TelegramHandler, telegram_configured
from app.alerts.webhook_handler import SlackWebhookHandler, WebhookHandler
from app.alerts.whatsapp_handler import WhatsAppCloudHandler, whatsapp_configured
from app.camera.clock_probe import drift_seconds, probe_rtsp_clock
from app.camera.credential_store import CredentialError, effective_source_uri
from app.camera.health import HealthEvent, HealthTracker
from app.camera.http_client import SourceError
from app.camera.source import CameraSource
from app.camera.source_security import validate_camera_source
from app.camera.view_guard import (
    decode_reference,
    encode_thumbnail,
    is_view_changed,
    make_thumbnail,
)
from app.core.config import settings
from app.core.detector import PPEDetector
from app.core.frame_annotator import annotate_frame, fit_letterbox
from app.core.head_state import SAMPLE_INTERVAL_SECONDS, HeadAssessment, assess_heads
from app.core.inference_queue import InferenceQueue
from app.core.logging import get_logger
from app.core.ppe import canonical_class_name, display_classes, sanitize_enabled_classes
from app.core.restricted import RestrictedEntryChecker, restricted_entries
from app.core.violation_checker import ViolationChecker, apply_persist_floor
from app.core.zone_windows import window_from_row
from app.core.zones import Zone, apply_zones, dropped_by_gate, normalize_polygon, owning_person
from app.db.repository import record_alert_log, record_health_event, save_violation

logger = get_logger(__name__)

# Frames to watch before the first view reference is stored. A camera that has just
# opened is still settling (auto-exposure, a person walking past the lens), and a
# reference taken from that moment would flag a change immediately.
_VIEW_BASELINE_FRAMES = 15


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
    # When this camera last wrote a head-state sample, on the monotonic clock. The tally is
    # per hour and sampled once a minute, so it never becomes a function of the frame rate.
    # -inf, not 0.0: the monotonic clock starts at boot, so 0.0 would suppress the first
    # sample for a minute after every reboot.
    head_state_sampled_at: float = float("-inf")
    # Work/ignore zones for this camera, loaded when the worker starts, plus the mode a
    # camera falls back to when it has no work zone ("silent" or "whole_frame").
    zones: list = field(default_factory=list)
    # Default preserves the behaviour that existed before zones: a camera with no zone
    # alerts on the whole frame. Only a camera whose stored mode says "silent" is quiet.
    zone_mode: str = "whole_frame"
    # "anchored" keeps the historical gate; "unanchored" keeps a PPE box with no person and
    # flags it; "off" does not apply zones at all.
    zone_gate_mode: str = "anchored"
    alert_sent_until: float = 0.0
    last_det_log: float = 0.0
    # Model time for the last processed frame, and how long that frame waited for the
    # model to be free. Reported separately: the old single number logged the wait as
    # inference time, which made a four-camera site look like a slow model.
    last_inference_ms: float = 0.0
    last_queue_wait_ms: float = 0.0
    last_processing_ms: float = 0.0
    # The frame this camera is currently putting through the model. The reader keeps
    # reading while it runs and drops newer frames instead of queueing them.
    processing_task: asyncio.Task | None = None
    # Set by the frame task's done-callback, so a failure is visible even when the source
    # stops delivering at the same moment and the reader never looks at the task again.
    processing_failure: BaseException | None = None
    # Smoothed interval between processed frames, used for the staleness threshold.
    frame_interval_seconds: float = 0.0
    # Camera health: whether it is broadcasting, whether it was moved, whether its clock
    # is right, and whether the stream is big enough to see a person at the site distance.
    health: HealthTracker | None = None
    # The URI this camera opens with (with credentials, in memory only). The clock probe
    # strips them before it asks the device for its time.
    probe_uri: str | None = None
    # A small reference of the view, and a small thumbnail of the newest frame so a
    # confirmation can re-baseline immediately instead of waiting for the next frame.
    view_ref: object | None = None
    view_thumb: object | None = None
    view_check_at: float = 0.0
    # PPE detections the zone gate discarded since the last database write, and when that
    # write last happened. The count is what makes a badly drawn zone visible on screen.
    gate_drop_buffer: int = 0
    gate_drop_flushed_at: float = 0.0
    view_baseline_frames: int = 0
    view_change_streak: int = 0
    clock_probe_at: float = 0.0


async def _newest_violation_id(session, camera_id: int, rule: str) -> int | None:
    """The newest violation row for this camera and rule, or None if there is not one.

    Read from the database rather than remembered in memory, because a restart is exactly
    when the answer matters: an in-memory map would write NULL for every held-back alert
    after a restart, and the console would then report "none held back" for a violation whose
    alerts are being held back right now. Violations are stored under the checkpoint's
    negative class name (``NO-Hardhat``) while the repeat rules are keyed by the product's
    rule name (``helmet``); this is where the two vocabularies meet.
    """
    from sqlalchemy import select

    from app.core.ppe import PPE_CLASSES
    from app.db.models import Violation

    contract = PPE_CLASSES.get(rule)
    if contract is None:
        return None
    return (
        await session.execute(
            select(Violation.id)
            .where(
                Violation.camera_id == camera_id,
                Violation.violation_type == contract["negative"],
            )
            .order_by(Violation.timestamp.desc(), Violation.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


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
            # One continuous incident is one alert: the rule has to clear before it may
            # alert again, or the supervisor mutes the channel and the product is blind.
            rearm_seconds=settings.ALERT_REARM_SECONDS,
        )

        # Restricted zones are not a PPE rule: any person inside one is the event. They keep
        # their own timers, so a bare head and a forbidden area never share a cooldown, and
        # the PPE gate can be off on a camera whose restricted polygon still has to fire.
        self._restricted = RestrictedEntryChecker(
            cooldown_seconds=settings.ALERT_COOLDOWN_SECONDS,
            persist_seconds=apply_persist_floor(
                settings.VIOLATION_PERSIST_SECONDS,
                settings.VIOLATION_PERSIST_FLOOR_SECONDS,
            ),
            rearm_seconds=settings.ALERT_REARM_SECONDS,
        )

        self._dispatcher = AlertDispatcher(self._build_alert_handlers())
        # Alerts leave the frame loop as rows in the database, written with the violation they
        # belong to, and this worker drains them: a slow mail server must never hold up frame
        # processing, and a full one must never cost the alert.
        self._alert_outbox = AlertOutboxWorker(self._dispatcher)
        self._alert_task: asyncio.Task | None = None
        # Camera health has its own path out: a blind camera is announced even when there
        # are no violations to dispatch, so it cannot wait behind the alert queue.
        self._telegram: TelegramHandler | None = (
            TelegramHandler() if telegram_configured() else None
        )
        self._whatsapp: WhatsAppCloudHandler | None = (
            WhatsAppCloudHandler() if whatsapp_configured() else None
        )
        self._health_tasks: set[asyncio.Task] = set()
        self._health_task: asyncio.Task | None = None
        # The shared model's counters are written down as they move, so a killed process
        # cannot take the evidence of dropped frames with it.
        self._counts_task: asyncio.Task | None = None
        self._counted_since: datetime | None = None
        # Until the stored totals have been read, this process has no business writing its
        # own. A start during a database outage must leave the row alone, not zero it.
        self._counters_loaded = False
        # Whether the camera list has been read. None means never attempted, False means the
        # read failed - which is not the same fact as a plant with no cameras in it, and the
        # health surface says which of the two it is.
        self._cameras_loaded: bool | None = None
        self._reload_task: asyncio.Task | None = None

    def _build_alert_handlers(self) -> list[AlertHandler]:
        handlers: list[AlertHandler] = []
        if telegram_configured():
            handlers.append(TelegramHandler())
        if whatsapp_configured():
            handlers.append(WhatsAppCloudHandler())
        # Stripped, and every half required: a single space in any of these fields used to build a
        # handler that fails on every send, which is the same lie as a channel that is not there.
        if all(
            value.strip()
            for value in (
                settings.SENDER_EMAIL,
                settings.RECEIVER_EMAIL,
                settings.EMAIL_PASSWORD,
                settings.SMTP_HOST,
            )
        ):
            handlers.append(EmailHandler())
        if settings.SLACK_WEBHOOK_URL.strip():
            handlers.append(
                SlackWebhookHandler(
                    settings.SLACK_WEBHOOK_URL,
                    timeout=settings.WEBHOOK_TIMEOUT_SECONDS,
                )
            )
        if settings.WEBHOOK_URL.strip():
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
        await self._restore_inference_counters()
        await self._load_active_cameras()

        self._cleanup_task = asyncio.create_task(self._cleanup_loop(), name="frame-cleanup")
        self._health_task = asyncio.create_task(self._health_loop(), name="camera-health")
        self._counts_task = asyncio.create_task(
            self._flush_counters_loop(), name="inference-counters"
        )
        if not self._cameras_loaded:
            # A box that reboots before its database is ready used to come up watching nothing
            # and stay that way until an operator restarted the service. This is the retry that
            # closes the last hole in the outage story: the API answers, the streams come back,
            # the counters survive, and the cameras themselves arrive once the database does.
            self._reload_task = asyncio.create_task(
                self._camera_reload_loop(), name="camera-reload"
            )

    async def _load_active_cameras(self) -> bool:
        """Read the active cameras, and start the ones that are not already running.

        The return value is the point of the split. An empty list from a database that answered
        is a plant with no cameras; an empty list from a database that did not answer is a plant
        nobody has read. Nothing downstream may confuse the two, and this is the only place
        that knows which one happened.
        """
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
                        Zone(
                            kind=row.kind,
                            polygon=normalize_polygon(row.polygon),
                            name=row.name,
                            # Only a restricted zone carries hours. A row that somehow has a
                            # window on another kind is still loaded, armed round the clock,
                            # rather than refusing to start the camera over a bad row.
                            window=(
                                window_from_row(row)
                                if getattr(row, "kind", "") == "restricted"
                                else None
                            ),
                            vest_colour=getattr(row, "vest_colour", None),
                            vest_tolerance_degrees=getattr(row, "vest_tolerance_degrees", None),
                        )
                    )
        except Exception as exc:
            self._cameras_loaded = False
            logger.error(
                "Could not read the active camera list (%s): this is not a plant without "
                "cameras, it is a list that was not read, and it will be read again in %.0fs",
                type(exc).__name__,
                settings.CAMERA_RELOAD_INTERVAL_SECONDS,
            )
            return False

        for cam in cameras:
            if cam.id in self._entries:
                # Already running: started by the API while the list was unread, or by an
                # earlier pass of this same read. Starting it again is the duplicate this
                # retry must never create, so the row is skipped rather than re-launched.
                continue
            try:
                opened = await self._launch_camera(
                    cam.id,
                    cam.source_type,
                    effective_source_uri(cam),
                    cam.enabled_classes,
                    **({"auth_mode": cam.auth_mode} if cam.auth_mode != "basic" else {}),
                    zones=zones_by_camera.get(cam.id, []),
                    zone_mode=getattr(cam, "zone_mode", "whole_frame"),
                    zone_gate_mode=getattr(cam, "zone_gate_mode", "anchored"),
                    view_ref_bytes=getattr(cam, "view_ref_jpeg", None),
                    zones_stale=getattr(cam, "zones_stale_at", None) is not None,
                    probe_uri=cam.source_uri,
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

        self._cameras_loaded = True
        return True

    async def _camera_reload_loop(self) -> None:
        """Keep trying to read the camera list until it has been read once.

        It runs only while the list is unread, so a healthy start carries no poll: a camera
        added later is started by the API that creates it, and this exists for the one case
        that has no other path - a manager that started against a database that was not there.
        ``_launch_camera`` refuses a camera that is already running, so a camera an operator
        started by hand while the list was unread is not started a second time.
        """
        while not self._cameras_loaded:
            await asyncio.sleep(settings.CAMERA_RELOAD_INTERVAL_SECONDS)
            if await self._load_active_cameras():
                logger.info(
                    "Camera list read once the database answered; %d camera(s) restored",
                    len(self._entries),
                )

    @staticmethod
    async def _retire_processing_task(entry: _CameraEntry) -> None:
        """Cancel and await the in-flight frame task.

        A task that already failed has had its exception recorded by the reader loop, so
        awaiting it again must not raise a second time and mask the shutdown path.
        """
        task = entry.processing_task
        entry.processing_task = None
        if task is None:
            return
        if not task.done():
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    async def stop(self) -> None:
        # Whatever is already owed gets a bounded chance to go out before the worker stops.
        # Anything left stays in the database, and the next start drains it.
        for task_attr in ("_cleanup_task", "_health_task", "_counts_task", "_reload_task"):
            task = getattr(self, task_attr)
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                setattr(self, task_attr, None)
        if self._health_tasks:
            # A health notice already being written gets the same bounded chance the
            # alert queue gets: cancelling it mid-commit loses the notice and can leave
            # the database connection half-written.
            await asyncio.wait(
                list(self._health_tasks),
                timeout=settings.ALERT_SHUTDOWN_DRAIN_SECONDS,
            )
            for pending in list(self._health_tasks):
                pending.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pending
            self._health_tasks.clear()

        for entry in list(self._entries.values()):
            if entry.task:
                entry.task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await entry.task

            await self._retire_processing_task(entry)
            await entry.source.release()
        self._entries.clear()
        await self._drain_alerts()
        if self._alert_task is not None:
            self._alert_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._alert_task
            self._alert_task = None
        # The last numbers before the pool goes away. A clean stop loses nothing; a killed
        # process loses at most INFERENCE_COUNTER_FLUSH_SECONDS of counting.
        await self._save_inference_counters()
        self._inference.shutdown()
        from app.alerts.telegram_handler import aclose_shared_client as close_telegram
        from app.alerts.webhook_handler import aclose_shared_client
        from app.alerts.whatsapp_handler import aclose_shared_client as close_whatsapp

        await aclose_shared_client()
        await close_telegram()
        await close_whatsapp()

    # ------------------------------------------------------------------
    # Source building & validation
    # ------------------------------------------------------------------

    def _build_source(
        self, source_type: str, source_uri: str, auth_mode: str = "basic"
    ) -> CameraSource:
        index = int(source_uri) if source_type == "usb" else None
        validated = validate_camera_source(source_type, source_uri, device_index=index)
        if source_type in {"rtsp", "rtsps", "dvr"}:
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

    async def _seed_repeat_rules(self, camera_id: int, enabled_classes: list[str] | None) -> None:
        """Rebuild the cooldown from the newest delivered alert for this camera and rule.

        The in-memory ledger already survives a stop, a reconnect and a read failure. This
        covers the one thing it cannot: a restart of the process. The evidence window still
        has to be rebuilt from live frames, and the rearm still has to see the incident clear;
        only the fact that we already told someone is carried across.
        """
        try:
            from sqlalchemy import func, select

            from app.core.ppe import PPE_CLASSES, sanitize_enabled_classes
            from app.db.models import Violation
            from app.db.session import AsyncSessionLocal

            rules = sanitize_enabled_classes(enabled_classes)
            negatives = {PPE_CLASSES[rule]["negative"]: rule for rule in rules}
            if not negatives:
                return
            async with AsyncSessionLocal() as session:
                rows = (
                    await session.execute(
                        select(Violation.violation_type, func.max(Violation.timestamp))
                        .where(Violation.camera_id == camera_id)
                        .group_by(Violation.violation_type)
                    )
                ).all()
            now = datetime.now(UTC).replace(tzinfo=None)
            for violation_type, last_at in rows:
                rule = negatives.get(str(violation_type))
                if rule is None or last_at is None:
                    continue
                seconds_ago = (now - last_at).total_seconds()
                # Older than a day cannot matter: both windows are minutes, not hours.
                if 0 <= seconds_ago <= 86400:
                    self._checker.seed_last_delivery(camera_id, rule, seconds_ago)
                    logger.info(
                        "Camera %d rule %s: last alert was %.0fs ago; cooldown carried over",
                        camera_id,
                        rule,
                        seconds_ago,
                    )
        except Exception as exc:
            logger.debug("Could not seed repeat rules (%s)", type(exc).__name__)

    @staticmethod
    async def _load_persisted_state(camera_id: int) -> dict:
        """Health state that outlives a restart: view reference and stale-zone flag."""
        try:
            from app.db.models import Camera
            from app.db.session import AsyncSessionLocal

            async with AsyncSessionLocal() as session:
                camera = await session.get(Camera, camera_id)
                if camera is None:
                    return {}
                return {
                    "view_ref_bytes": camera.view_ref_jpeg,
                    "zones_stale": camera.zones_stale_at is not None,
                    "probe_uri": camera.source_uri,
                }
        except Exception as exc:
            logger.debug("Could not load persisted camera state (%s)", type(exc).__name__)
            return {}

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
        zone_gate_mode: str = "anchored",
        view_ref_bytes: bytes | None = None,
        zones_stale: bool = False,
        probe_uri: str | None = None,
    ) -> bool:
        # Every path that brings a camera up goes through here, including the automatic
        # resume after a service restart. A restart must not hand out a second alert for an
        # incident that was already reported.
        await self._seed_repeat_rules(camera_id, enabled_classes)
        await self._seed_restricted_deliveries(camera_id)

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

            if probe_uri is None:
                persisted = await self._load_persisted_state(camera_id)
                probe_uri = persisted.get("probe_uri")
                view_ref_bytes = persisted.get("view_ref_bytes")
                zones_stale = bool(persisted.get("zones_stale"))

            entry = _CameraEntry(
                camera_id=camera_id,
                source=source,
                enabled_classes=sanitize_enabled_classes(enabled_classes),
                zones=list(zones or []),
                zone_mode=zone_mode,
                zone_gate_mode=zone_gate_mode,
                probe_uri=probe_uri or source_uri,
                health=HealthTracker(
                    camera_id,
                    # The floor only: every read below syncs this to the same per-camera
                    # number is_running uses, so the two cannot disagree.
                    stale_seconds=settings.CAMERA_FRAME_STALE_SECONDS,
                    min_width=settings.STREAM_MIN_WIDTH,
                    min_height=settings.STREAM_MIN_HEIGHT,
                    drift_warn_seconds=settings.CLOCK_DRIFT_WARN_SECONDS,
                    clock_probe_enabled=settings.CLOCK_PROBE_ENABLED,
                ),
                view_ref=decode_reference(view_ref_bytes),
            )
            if zones_stale:
                # A camera that was moved before the restart is still moved now. Do not
                # come back up quietly scoring against geometry nobody has confirmed.
                entry.health.view_changed = True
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
        # A console start must run the gate the camera is configured with. It used to be
        # omitted here, so a camera set to `off` or `unanchored` silently came back as
        # `anchored` after any restart from the screen, and only a service restart restored
        # the operator's choice.
        zone_gate_mode: str = "anchored",
        view_ref_bytes: bytes | None = None,
        zones_stale: bool = False,
        probe_uri: str | None = None,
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
            zone_gate_mode=zone_gate_mode,
            view_ref_bytes=view_ref_bytes,
            zones_stale=zones_stale,
            probe_uri=probe_uri,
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
                self.get_last_error(camera_id)
                if self.get_connection_status(camera_id) == "error"
                else None
            ) or (
                # A clip has no address and no authentication to check; what goes wrong
                # there is the encoding, and the operator needs to be told which fix to try.
                "فُتح الملف لكن لم يصل منه إطار صالح في المهلة المحددة. الملف غالبًا "
                "مُصدَّر بنسخ مباشر من الـDVR أو بترميز لا يفكّه العارض؛ أعد تصديره "
                "H.264 داخل MP4 ثم ارفعه من جديد."
                if source_type == "file"
                else "فُتح المصدر لكن لم يصل إطار فيديو في المهلة المحددة؛ راجع العنوان والمصادقة وتوفّر الفيديو."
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
            if entry.health is not None:
                # A camera the operator stopped is off, not broken: no fault, no alert.
                entry.health.mark_stopped()

            if entry.task:
                entry.task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await entry.task

            await self._retire_processing_task(entry)

            await entry.source.release()
            self._entries.pop(camera_id, None)

            # reset checker state
            self._checker.reset(camera_id)
            self._restricted.reset(camera_id)

            logger.info("Camera %d stopped", camera_id)
            return True

    def set_zones(self, camera_id: int, zones: list) -> bool:
        """Replace a running camera's zones, so a drawing change takes effect on the next frame.

        A camera that is not running has no entry: its worker loads the zones when it starts,
        and returning False says so rather than pretending something was applied.
        """
        entry = self._entries.get(camera_id)
        if entry is None:
            return False
        entry.zones = list(zones)
        # New geometry, new evidence: a person standing in the old polygon says nothing about
        # the new one, so both persistence windows start again instead of alerting instantly.
        self._checker.reset(camera_id)
        self._restricted.reset(camera_id)
        return True

    def update_enabled_classes(self, camera_id: int, enabled_classes: list[str] | None) -> None:
        entry = self._entries.get(camera_id)
        if not entry:
            return
        entry.enabled_classes = sanitize_enabled_classes(enabled_classes)
        self._checker.reset(camera_id)
        self._restricted.reset(camera_id)

    # ------------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------------

    async def _seed_restricted_deliveries(self, camera_id: int) -> None:
        """Carry a restricted-zone cooldown across a restart of the process.

        Same idea as the PPE rules, keyed by the zone name instead of the rule: the newest
        entry recorded for that camera and zone decides whether the supervisor has already
        been told about the person standing there.
        """
        try:
            from sqlalchemy import func, select

            from app.core.restricted import RESTRICTED_VIOLATION_TYPE
            from app.db.models import Violation
            from app.db.session import AsyncSessionLocal

            async with AsyncSessionLocal() as session:
                rows = (
                    await session.execute(
                        select(Violation.zone, func.max(Violation.timestamp))
                        .where(
                            Violation.camera_id == camera_id,
                            Violation.violation_type == RESTRICTED_VIOLATION_TYPE,
                        )
                        .group_by(Violation.zone)
                    )
                ).all()
            now = datetime.now(UTC).replace(tzinfo=None)
            for zone, last_at in rows:
                if not zone or last_at is None:
                    continue
                seconds_ago = (now - last_at).total_seconds()
                if 0 <= seconds_ago <= 86400:
                    self._restricted.seed_last_delivery(camera_id, str(zone), seconds_ago)
        except Exception as exc:
            logger.debug("Could not seed restricted-zone deliveries (%s)", type(exc).__name__)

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
    def _merge_head_counts(counts: dict, heads: HeadAssessment) -> dict:
        """Put the three head states beside the class counts, never into them.

        ``hardhat`` stays the number of hardhat boxes the model drew; ``head_helmet`` is the
        number of heads the checkpoint could actually support as helmeted, and the two are not
        the same number on a head covered by a cap. A screen that reads the first as compliance
        is the false-compliance signal this product refuses, so the honest counts are the
        ``head_*`` ones and they are named so they cannot be confused with the box counts.
        """
        counts.update({f"head_{state}": value for state, value in heads.counts.items()})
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
        # A frame that cannot be written is a real failure on a real site (a full disk, a
        # permissions mistake on the frames directory), and it must not take the event with it:
        # an operator who is told "worker without a helmet, no picture" can still walk over
        # there, while an event that is silently dropped reads as a safe site.
        rel_path: str | None = None
        evidence_failed = False
        try:
            rel_path = await self._save_violation_frame(loop, entry.camera_id, frame)
        except Exception as exc:
            evidence_failed = True
            logger.error(
                "Camera %d evidence frame not saved (%s); the violation is recorded and "
                "alerted without it",
                entry.camera_id,
                type(exc).__name__,
            )
        entry.alert_sent_until = time.time() + settings.ALERT_DISPLAY_SECONDS

        for violation in violations:
            violation.frame_path = rel_path
            violation.reason = EVIDENCE_NOT_SAVED if evidence_failed else None

            violation_id = await save_violation(
                violation, alert_channels=self._alert_outbox.channels()
            )
            violation.violation_id = violation_id

            await record_alert_log(
                violation_id=violation_id,
                handler_type="db",
                success=violation_id is not None,
                # A code, like every other writer into this column: the screen translates it.
                error_msg=None if violation_id is not None else PERSIST_FAILED,
            )

            if evidence_failed:
                # The failure summary is where an officer looks when a shift produced fewer
                # alerts than it should have; a lost picture has to appear there too.
                await record_alert_log(
                    violation_id=violation_id,
                    handler_type="evidence",
                    success=False,
                    error_msg=EVIDENCE_NOT_SAVED,
                )

            self._ensure_alert_worker()
            self._alert_outbox.wake()

    # ------------------------------------------------------------------
    # Camera health: blind, moved, or lying about the time
    # ------------------------------------------------------------------

    async def _record_zone_gate_drops(self, entry: _CameraEntry, dropped: int) -> None:
        """Count the alerts the zone gate threw away, per camera and per minute.

        Written at most every five seconds so a camera at two frames a second does not turn
        into a database writer. Never raises: a counting failure must not stop the frame loop,
        and the number is diagnostic, not an alert.
        """
        entry.gate_drop_buffer += dropped
        now = time.monotonic()
        if now - entry.gate_drop_flushed_at < 5.0:
            return
        pending, entry.gate_drop_buffer = entry.gate_drop_buffer, 0
        entry.gate_drop_flushed_at = now
        if pending <= 0:
            return
        bucket = datetime.now(UTC).replace(second=0, microsecond=0, tzinfo=None)
        try:
            from sqlalchemy import select

            from app.db.models import ZoneGateDrop
            from app.db.session import AsyncSessionLocal

            async with AsyncSessionLocal() as session:
                row = (
                    await session.execute(
                        select(ZoneGateDrop).where(
                            ZoneGateDrop.camera_id == entry.camera_id,
                            ZoneGateDrop.bucket == bucket,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    session.add(
                        ZoneGateDrop(camera_id=entry.camera_id, bucket=bucket, dropped=pending)
                    )
                else:
                    row.dropped = row.dropped + pending
                await session.commit()
        except Exception as exc:
            logger.warning(
                "Camera %d zone-gate drop count not saved (%s); continuing",
                entry.camera_id,
                type(exc).__name__,
            )

    async def _record_head_states(self, entry: _CameraEntry, heads: HeadAssessment) -> None:
        """Keep a per-hour count of what this camera could say about the heads it saw.

        Sampled at most once a minute per camera: the count tells a supervisor where to look,
        it is not a record of every frame, and a frame loop at five frames a second would
        otherwise turn the crew's numbers into a measure of the frame rate. Nothing is written
        for a camera whose helmet rule is off, because a site that does not watch helmets is
        not asking this question.

        Never raises: a counting failure must not stop the frame loop, and the count is
        information, not an alert.
        """
        if "helmet" not in entry.enabled_classes or not heads.readings:
            return
        now = time.monotonic()
        if now - entry.head_state_sampled_at < SAMPLE_INTERVAL_SECONDS:
            return
        entry.head_state_sampled_at = now
        counts = heads.counts
        bucket = datetime.now(UTC).replace(minute=0, second=0, microsecond=0, tzinfo=None)
        try:
            from sqlalchemy import select

            from app.core.head_state import HEAD_STATES
            from app.db.models import HeadStateTally
            from app.db.session import AsyncSessionLocal

            helmet, no_helmet, uncertain = (counts[state] for state in HEAD_STATES)
            async with AsyncSessionLocal() as session:
                row = (
                    await session.execute(
                        select(HeadStateTally).where(
                            HeadStateTally.camera_id == entry.camera_id,
                            HeadStateTally.bucket_start == bucket,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    session.add(
                        HeadStateTally(
                            camera_id=entry.camera_id,
                            bucket_start=bucket,
                            helmet=helmet,
                            no_helmet=no_helmet,
                            uncertain=uncertain,
                            updated_at=datetime.now(UTC).replace(tzinfo=None),
                        )
                    )
                else:
                    row.helmet = row.helmet + helmet
                    row.no_helmet = row.no_helmet + no_helmet
                    row.uncertain = row.uncertain + uncertain
                    row.updated_at = datetime.now(UTC).replace(tzinfo=None)
                await session.commit()
        except Exception as exc:
            logger.warning(
                "Camera %d head-state tally not saved (%s); continuing",
                entry.camera_id,
                type(exc).__name__,
            )

    async def _record_suppressions(self, entry: _CameraEntry, suppressions: list) -> None:
        """Write down the alerts the cooldown or the rearm window decided not to send.

        A suppressed alert is not a delivered one: it lands in its own table so a screen can
        count it without ever inflating the delivered totals. Never raises - a counting failure
        must not stop the frame loop.
        """
        if not suppressions:
            return
        try:
            from sqlalchemy import select

            from app.db.models import AlertSuppression
            from app.db.session import AsyncSessionLocal

            bucket = datetime.now(UTC).replace(second=0, microsecond=0, tzinfo=None)
            async with AsyncSessionLocal() as session:
                for item in suppressions:
                    row = (
                        await session.execute(
                            select(AlertSuppression).where(
                                AlertSuppression.camera_id == item.camera_id,
                                AlertSuppression.rule == item.rule,
                                AlertSuppression.reason == item.reason,
                                AlertSuppression.bucket == bucket,
                            )
                        )
                    ).scalar_one_or_none()
                    violation_id = await _newest_violation_id(session, item.camera_id, item.rule)
                    if row is None:
                        session.add(
                            AlertSuppression(
                                camera_id=item.camera_id,
                                rule=item.rule,
                                reason=item.reason,
                                bucket=bucket,
                                violation_id=violation_id,
                                suppressed=1,
                            )
                        )
                    else:
                        row.suppressed = row.suppressed + 1
                        if row.violation_id is None:
                            # A row written before the incident had a stored violation picks
                            # the link up on the next repeat; nothing is guessed.
                            row.violation_id = violation_id
                await session.commit()
        except Exception as exc:
            logger.warning(
                "Camera %d suppressed-alert count not saved (%s); continuing",
                entry.camera_id,
                type(exc).__name__,
            )

    async def _note_visibility(self, entry: _CameraEntry, detections: list) -> None:
        """Feed the honesty layer, before the gate drops the evidence.

        Measured on the raw detections because the gate is exactly what discards a PPE box
        with no person: the point is that those boxes keep arriving while persons do not.
        """
        if entry.health is None:
            return
        persons = [d for d in detections if d.class_name == "Person"]
        unanchored = sum(
            1
            for d in detections
            if d.class_name.upper().startswith("NO-") and owning_person(d, persons) is None
        )
        events = entry.health.note_visibility(unanchored, len(persons))
        if events:
            await self._announce_health(entry, events)

    async def _check_view(self, entry: _CameraEntry, frame, detections, now: float) -> None:
        """Compare the live view with the stored reference, at most every few seconds."""
        if not settings.VIEW_GUARD_ENABLED or entry.health is None:
            return
        if entry.view_ref is None:
            entry.view_baseline_frames += 1
            if entry.view_baseline_frames >= _VIEW_BASELINE_FRAMES:
                await self._baseline_view(entry)
            return
        if entry.health.view_changed:
            return
        if now - entry.view_check_at < settings.VIEW_GUARD_INTERVAL_SECONDS:
            return
        entry.view_check_at = now
        boxes = [(d.x1, d.y1, d.x2, d.y2) for d in detections]
        changed, fraction = is_view_changed(
            entry.view_ref,
            frame,
            settings.VIEW_GUARD_CHANGE_THRESHOLD,
            ignore_boxes=boxes,
        )
        entry.view_change_streak = entry.view_change_streak + 1 if changed else 0
        if entry.view_change_streak < settings.VIEW_GUARD_CONSECUTIVE_CHECKS:
            return
        events = entry.health.note_view(True, fraction)
        await self._set_zones_stale(entry.camera_id, True)
        logger.warning(
            "Camera %d view changed (%.0f%% of blocks); its zones need confirmation",
            entry.camera_id,
            fraction * 100,
        )
        await self._announce_health(entry, events)

    async def _baseline_view(self, entry: _CameraEntry) -> None:
        if entry.view_thumb is None:
            return
        payload = encode_thumbnail(entry.view_thumb)
        entry.view_ref = entry.view_thumb
        entry.view_baseline_frames = 0
        # Check the very next frame instead of waiting a full interval. The reference was
        # taken from a view that has already settled, so a camera that is pointed
        # somewhere else is caught now rather than up to 30 seconds from now, which is
        # what left a fresh camera unprotected for the first minute after it opened.
        entry.view_check_at = 0.0
        await self._save_view_reference(entry.camera_id, payload)
        logger.info("Camera %d view reference stored", entry.camera_id)

    @staticmethod
    def _note_frames_resumed(entry: _CameraEntry) -> None:
        """Frames are arriving again: check the view on this frame, not a tick later.

        A camera that was knocked loose while its stream was down is exactly the case
        this guard exists for, and waiting for the next interval left it unprotected for
        up to a minute after every reconnect. The interval between checks is unchanged:
        shortening it buys false flags from forklifts, lamp banks and sunrise, and every
        false flag stops violations counting until a person confirms the view.
        """
        entry.view_check_at = 0.0
        entry.view_change_streak = 0

    @staticmethod
    async def _save_view_reference(camera_id: int, payload: bytes) -> None:
        from app.db.models import Camera
        from app.db.session import AsyncSessionLocal

        try:
            async with AsyncSessionLocal() as session:
                camera = await session.get(Camera, camera_id)
                if camera is None:
                    return
                camera.view_ref_jpeg = payload
                camera.view_ref_at = datetime.now(UTC).replace(tzinfo=None)
                camera.zones_stale_at = None
                await session.commit()
        except Exception as exc:
            logger.warning("Could not store the view reference (%s)", type(exc).__name__)

    @staticmethod
    async def _set_zones_stale(camera_id: int, stale: bool) -> None:
        from app.db.models import Camera
        from app.db.session import AsyncSessionLocal

        try:
            async with AsyncSessionLocal() as session:
                camera = await session.get(Camera, camera_id)
                if camera is None:
                    return
                camera.zones_stale_at = datetime.now(UTC).replace(tzinfo=None) if stale else None
                await session.commit()
        except Exception as exc:
            logger.warning("Could not record the zone state (%s)", type(exc).__name__)

    async def confirm_view(self, camera_id: int) -> bool:
        """A person looked at the picture and says the zones still describe the area."""
        entry = self._entries.get(camera_id)
        if entry is None or entry.health is None or entry.view_thumb is None:
            return False
        payload = encode_thumbnail(entry.view_thumb)
        entry.view_ref = entry.view_thumb
        entry.view_change_streak = 0
        # Same reasoning as the first baseline: the reference is the current view, so the
        # next frame can be judged immediately.
        entry.view_check_at = 0.0
        events = entry.health.confirm_view()
        await self._save_view_reference(camera_id, payload)
        await self._announce_health(entry, events)
        logger.info("Camera %d view confirmed; zones are valid again", camera_id)
        return True

    def set_zone_gate_mode(self, camera_id: int, mode: str) -> bool:
        """Apply a gate mode to the running worker, so the choice takes effect now."""
        entry = self._entries.get(camera_id)
        if entry is None:
            return False
        entry.zone_gate_mode = mode
        return True

    def camera_health(self, camera_id: int) -> dict | None:
        entry = self._entries.get(camera_id)
        if entry is None or entry.health is None:
            return None
        self._sync_health_threshold(entry)
        return entry.health.snapshot(time.monotonic())

    async def _announce_health(self, entry: _CameraEntry, events: list[HealthEvent]) -> None:
        """Record a health change, then put it on the supervisor's phone.

        The record is awaited because it is one small insert on a transition, and a
        health notice that is lost in a background task is the same as a silent camera.
        The message itself is not awaited: a slow Telegram must never hold a frame.
        """
        for event in events:
            await record_health_event(
                entry.camera_id,
                event.kind,
                event.severity,
                event.message,
                event.details,
            )
            for channel in (self._telegram, self._whatsapp):
                if channel is None:
                    continue
                task = asyncio.create_task(
                    self._notify_health(channel, entry.camera_id, event),
                    name=f"health-notify-{entry.camera_id}",
                )
                self._health_tasks.add(task)
                task.add_done_callback(self._health_tasks.discard)

    async def _notify_health(self, channel, camera_id: int, event: HealthEvent) -> None:
        try:
            await channel.send_health(camera_id=camera_id, kind=event.kind, detail=event.message)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Health alert delivery failed (%s)", type(exc).__name__)

    async def _health_loop(self) -> None:
        """Watch every camera for silence, and ask the device for its clock now and then."""
        while True:
            await asyncio.sleep(settings.CAMERA_HEALTH_INTERVAL_SECONDS)
            now = time.monotonic()
            for entry in list(self._entries.values()):
                try:
                    if entry.health is None:
                        continue
                    self._sync_health_threshold(entry)
                    events = entry.health.check(now)
                    if events:
                        await self._announce_health(entry, events)
                    if (
                        settings.CLOCK_PROBE_ENABLED
                        and entry.probe_uri
                        and now - entry.clock_probe_at >= settings.CLOCK_PROBE_INTERVAL_SECONDS
                    ):
                        entry.clock_probe_at = now
                        # Tracked like the health notices: a probe writes a row, and a probe
                        # still running when the manager stops would write into a disposed
                        # engine. stop() waits for this set before the pool goes away.
                        probe = asyncio.create_task(
                            self._probe_clock(entry), name=f"clock-{entry.camera_id}"
                        )
                        self._health_tasks.add(probe)
                        probe.add_done_callback(self._health_tasks.discard)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning(
                        "Health check failed for camera %d (%s)",
                        entry.camera_id,
                        type(exc).__name__,
                    )

    async def _restore_inference_counters(self) -> bool:
        """Continue the shared model's counters where the last process left them.

        Returns whether the stored totals are now known. A load that failed at startup is
        retried here, and a late load adds what this process has counted so far to the stored
        totals instead of replacing them: the frames processed during the outage are real, and
        so are the ones in the row.
        """
        from app.db.repository import load_inference_counters

        if self._counters_loaded:
            # Already merged with this process's count. Seeding again would add the stored
            # totals a second time on top of a live count that already includes them.
            return True
        stored = await load_inference_counters()
        if not stored.get("loaded"):
            return False
        live = self._inference.stats()
        self._inference.seed(
            stored["completed"] + live["completed"], stored["dropped"] + live["dropped"]
        )
        # A fresh installation starts counting now, and says so; a restart keeps the period
        # the stored numbers already belong to.
        self._counted_since = stored["counted_since"] or datetime.now(UTC).replace(tzinfo=None)
        self._counters_loaded = True
        return True

    async def _save_inference_counters(self) -> None:
        from app.db.repository import save_inference_counters

        if not self._counters_loaded and not await self._restore_inference_counters():
            # The stored totals could not be read, so this process cannot know what it would
            # be writing over. Leave the row alone and try again on the next pass.
            return
        stats = self._inference.stats()
        stored_since = await save_inference_counters(
            stats["completed"], stats["dropped"], self._counted_since
        )
        # The first write is what starts the period: until then the numbers have none.
        self._counted_since = self._counted_since or stored_since

    async def _flush_counters_loop(self) -> None:
        """Write the counters down as they move, not only on a clean shutdown.

        A worker that is killed has no shutdown: without this, every frame it had counted
        since the last write is gone, and on a camera site that is exactly the outage the
        numbers exist to describe.
        """
        while True:
            await asyncio.sleep(settings.INFERENCE_COUNTER_FLUSH_SECONDS)
            await self._save_inference_counters()

    async def _probe_clock(self, entry: _CameraEntry) -> None:
        if entry.health is None or not entry.probe_uri:
            return
        device_time = await probe_rtsp_clock(
            entry.probe_uri, timeout=settings.CLOCK_PROBE_TIMEOUT_SECONDS
        )
        if device_time is None:
            # The device did not state its clock. Unknown is not the same as correct, so
            # the attempt is recorded and the card says the clock was not read instead of
            # rendering nothing, which used to look exactly like zero drift.
            entry.health.note_clock(None)
            return
        events = entry.health.note_clock(drift_seconds(device_time))
        if events:
            logger.warning(
                "Camera %d clock drift %.0fs against the server",
                entry.camera_id,
                entry.health.drift or 0,
            )
            await self._announce_health(entry, events)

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
        """Give the alerts already owed a bounded chance to go out before the worker stops.

        Nothing is lost if this runs out of time: the rows are still in the database, and the
        next start picks them up.
        """
        timeout = settings.ALERT_SHUTDOWN_DRAIN_SECONDS
        if timeout <= 0:
            logger.warning("Shutdown: not draining owed alerts (drain disabled)")
            return
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                # Bounded inside the pass too: one wedged channel must not hold the process
                # open past the window the operator allowed. The row stays claimed, and the
                # next start takes it back once its lease runs out.
                report = await asyncio.wait_for(self._alert_outbox.drain_once(), timeout=remaining)
            except TimeoutError:
                break
            except Exception as exc:
                logger.warning("Shutdown: alert outbox drain failed (%s)", type(exc).__name__)
                return
            if not report["claimed"]:
                return
        logger.info("Shutdown: owed alerts still being sent when the %.1fs drain ran out", timeout)

    async def _alert_worker(self) -> None:
        """Send owed alerts off the frame loop, until the manager stops."""
        await self._alert_outbox.run()

    def _on_frame_task_done(self, entry: _CameraEntry, task: asyncio.Task) -> None:
        """Record a frame task that failed, whether or not another frame ever arrives.

        The reader also re-raises the failure on the next frame, which ends the camera the
        way it always did. This callback covers the other case: the source stops at the
        same moment, no next frame comes, and the failure would otherwise stay invisible.
        """
        if task.cancelled():
            return
        failure = task.exception()
        if failure is None:
            return
        entry.processing_failure = failure
        if self._states.get(entry.camera_id, ("", None))[0] != "error":
            self._states[entry.camera_id] = (
                "error",
                "توقّفت معالجة الكاميرا؛ راجع المصدر وسجل التشغيل الآمن.",
            )
        logger.error("Camera %d processing failed (%s)", entry.camera_id, type(failure).__name__)

    async def _process_frame(self, entry: _CameraEntry, frame, now_mono: float) -> None:
        """Inference and everything downstream of it, for one frame.

        This runs as its own task so the camera's reader loop keeps pulling frames while
        the model works; the reader drops a newer frame instead of queueing it. Model time
        and the wait for the model are recorded separately.
        """
        camera_id = entry.camera_id
        detector = self.detector
        checker = self._checker
        cycle_started = time.perf_counter()
        try:
            inference_started = time.perf_counter()
            detections, model_ms = await self._inference.run_measured(camera_id, frame)
            waited_ms = (time.perf_counter() - inference_started) * 1000
            if detections is None:
                # The queue refused the frame: this camera already had one in flight.
                return
            # Model time comes back with this call's result, so a camera cannot be charged
            # for the frame the worker moved on to.
            entry.last_inference_ms = model_ms
            entry.last_queue_wait_ms = max(0.0, waited_ms - model_ms)
            # Zone gate: a negative class only counts when its person stands inside a
            # work zone and outside every ignore zone. A camera with no zone follows
            # its own mode, so a grandfathered camera keeps alerting everywhere.
            raw_detections = detections
            detections = apply_zones(
                detections,
                entry.zones,
                frame.shape[1],
                frame.shape[0],
                entry.zone_mode,
                entry.zone_gate_mode,
            )
            dropped = dropped_by_gate(raw_detections, detections)
            if dropped:
                await self._record_zone_gate_drops(entry, dropped)
            await self._note_visibility(entry, raw_detections)
            display_detections = self._filter_detections_for_display(
                entry.enabled_classes, detections
            )
            entry.latest_counts = self._compute_counts(display_detections)
            # What the checkpoint can actually say about each worker's head. Counted on the
            # full detection set, not the display filter, so a camera that hides the helmet
            # classes still tells the truth about the heads it saw; and the three counts go
            # into the live counters beside the class counts, never added to them.
            heads = assess_heads(detections)
            self._merge_head_counts(entry.latest_counts, heads)
            await self._record_head_states(entry, heads)

            supported = getattr(detector, "supported_negative_rules", None)
            if not isinstance(supported, frozenset):
                supported = None  # Explicit detector doubles may not have checkpoint metadata.
            # The detector already resolved conflicting PPE evidence for this frame
            # (`PPEDetector.detect` returns resolved detections), so every consumer below
            # reuses that result instead of resolving the same frame a second time.
            await self._check_view(entry, frame, detections, now_mono)
            zones_confirmed = entry.health is None or not entry.health.view_changed
            violations = (
                checker.check(
                    camera_id,
                    detections,
                    enabled_classes=entry.enabled_classes,
                    supported_negative_rules=supported,
                    already_resolved=True,
                )
                if zones_confirmed
                else []
            )
            # A restricted zone is a place nobody may stand in, so it needs no PPE evidence:
            # a Person box inside an armed polygon is the whole event. It is measured against
            # the same confirmed geometry as a PPE violation - a camera that was moved makes
            # the polygon describe the wrong ground, and an alert there would send a
            # supervisor to the wrong corner.
            if zones_confirmed and entry.zones:
                violations = [
                    *violations,
                    *self._restricted.check(
                        camera_id,
                        restricted_entries(
                            detections,
                            entry.zones,
                            frame.shape[1],
                            frame.shape[0],
                            frame=frame,
                        ),
                    ),
                ]
            # Alerts the repeat rules held back are real evidence with no alert sent; count them
            # so the screen can say so instead of reading as a calm night.
            await self._record_suppressions(entry, checker.drain_suppressions())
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
                    "cam=%d dets=%s model_ms=%.1f wait_ms=%.1f cycle_ms=%.1f",
                    camera_id,
                    sample,
                    entry.last_inference_ms,
                    entry.last_queue_wait_ms,
                    entry.last_processing_ms,
                )
        except asyncio.CancelledError:
            raise

    async def _process_loop(self, entry: _CameraEntry) -> None:
        camera_id = entry.camera_id

        checker = self._checker

        cancelled = False
        try:
            while True:
                # Why this read failed, when it did. Only an application-authored message may
                # be stored: a driver exception can carry the camera's URI and its credentials.
                failure_reason: str | None = None
                try:
                    frame = await entry.source.read_frame()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Camera %d read failed (%s)", camera_id, type(exc).__name__)
                    if isinstance(exc, SourceError):
                        self._states[camera_id] = ("retrying", str(exc))
                        failure_reason = str(exc)
                    else:
                        failure_reason = type(exc).__name__
                    frame = None
                if frame is None:
                    if getattr(entry.source, "exhausted", False):
                        # The clip ended because it was finished, not because the camera died:
                        # health must say so, or the watchdog reports a critical silence for a
                        # source that was only ever asked for one pass.
                        self._states[camera_id] = ("completed", None)
                        if entry.health is not None:
                            await self._announce_health(entry, entry.health.note_completed())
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
                        # The stream stopped delivering, and this loop is the first to know.
                        # Waiting for the health watchdog meant an outage shorter than its
                        # stale window - a DVR that reconnects, a switch that reboots - was
                        # never written down, so a site reviewing health afterwards saw
                        # nothing at all. Once per outage: the tracker holds the flag until a
                        # frame arrives, and that frame writes the recovery.
                        if entry.health is not None:
                            interruption = entry.health.note_interruption(
                                time.monotonic(), failure_reason
                            )
                            if interruption:
                                await self._announce_health(entry, interruption)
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
                    self._note_frames_resumed(entry)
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

                # Health is measured on the frame that actually arrived, before the
                # model sees it: a camera that stops delivering must be reported even
                # while the model is busy.
                frame_height, frame_width = frame.shape[:2]
                now_mono = time.monotonic()
                if frame_width * frame_height > settings.STREAM_MAX_PIXELS:
                    # The other end of STREAM_MIN_WIDTH: a frame too large to hold. The source
                    # has already decoded it - the shape only exists once it has - so what this
                    # stops is the worker retaining 192 MB of it, copying it into two inference
                    # slots and treating it as evidence. It is refused, said out loud, and the
                    # stream is left alone because the camera itself is fine.
                    if entry.health is not None:
                        refused = entry.health.note_oversized_frame(
                            now_mono, frame_width, frame_height, settings.STREAM_MAX_PIXELS
                        )
                        if refused:
                            await self._announce_health(entry, refused)
                    entry.latest_frame, entry.latest_counts = None, {}
                    await asyncio.sleep(settings.FRAME_READ_RETRY_DELAY_SECONDS)
                    continue
                if entry.health is not None:
                    frame_events = entry.health.note_frame(now_mono, frame_width, frame_height)
                    if frame_events:
                        await self._announce_health(entry, frame_events)
                entry.view_thumb = make_thumbnail(frame)

                # Read ahead: the camera keeps delivering frames while the model works on
                # the previous one, and a frame that arrives while this camera is still
                # busy is dropped and counted. Blocking the read on the model instead let
                # the decoder buffer grow behind a slow model, so a preview drifted seconds
                # behind the site while every camera looked "connected".
                if entry.processing_task is not None:
                    if not entry.processing_task.done():
                        if getattr(entry.source, "complete_analysis", False):
                            # A file is evidence, not a live view. Waiting here costs time - the
                            # whole clip at model speed - and that is the point: an analysis of a
                            # recorded incident that quietly skipped a third of it, and said
                            # nothing, is worse than a slower answer.
                            with contextlib.suppress(Exception):
                                await entry.processing_task
                        else:
                            self._inference.note_dropped(camera_id)
                            await asyncio.sleep(0)
                            continue
                    # A frame task that failed ends this camera exactly as a failure in the
                    # loop used to: recorded as an error, not retried forever in the dark.
                    failure = entry.processing_failure or entry.processing_task.exception()
                    if failure is not None:
                        raise failure
                entry.processing_task = asyncio.create_task(
                    self._process_frame(entry, frame, now_mono)
                )
                entry.processing_task.add_done_callback(
                    lambda task, entry=entry: self._on_frame_task_done(entry, task)
                )
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            cancelled = True
        except Exception as exc:
            self._states[camera_id] = (
                "error",
                "توقّفت معالجة الكاميرا؛ راجع المصدر وسجل التشغيل الآمن.",
            )
            if entry.processing_failure is not exc:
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
        """Remove frame files that no violation row refers to any more.

        Evidence is deleted by the retention sweep, which removes a violation and its picture
        in the same batch. This pass only collects files nothing points at - a row deleted
        while the picture was unreadable, a crash between the two - so a picture can never
        disappear while the violation that needs it is still in the record.
        """
        if settings.MAX_FRAME_AGE_DAYS <= 0:
            return
        candidates = await asyncio.get_running_loop().run_in_executor(
            None, self._old_frame_files, settings.MAX_FRAME_AGE_DAYS
        )
        if not candidates:
            return
        try:
            referenced = await self._referenced_frame_paths(candidates)
        except Exception as exc:
            # Fail closed: without the answer, deleting could remove evidence.
            logger.warning(
                "Frame cleanup skipped: could not read the referenced frames (%s)",
                type(exc).__name__,
            )
            return
        removed = 0
        for relative in candidates - referenced:
            try:
                (Path(settings.FRAMES_DIR) / relative).unlink()
                removed += 1
            except OSError:
                continue
        if removed:
            logger.info("Frame cleanup: removed %d unreferenced frame file(s)", removed)

    @staticmethod
    def _old_frame_files(max_age_days: int) -> set[str]:
        cutoff = time.time() - (max_age_days * 86400)
        found: set[str] = set()
        root_dir = Path(settings.FRAMES_DIR)
        for root, _dirs, files in os.walk(root_dir):
            for fname in files:
                if not fname.lower().endswith((".jpg", ".jpeg", ".png")):
                    continue
                fpath = os.path.join(root, fname)
                try:
                    if os.path.getmtime(fpath) < cutoff:
                        found.add(Path(fpath).relative_to(root_dir).as_posix())
                except OSError:
                    continue
        return found

    @staticmethod
    async def _referenced_frame_paths(candidates: set[str]) -> set[str]:
        """Which of these files a violation row still points at."""
        from sqlalchemy import select

        from app.db.models import Violation
        from app.db.session import AsyncSessionLocal

        ordered = sorted(candidates)
        referenced: set[str] = set()
        async with AsyncSessionLocal() as session:
            for start in range(0, len(ordered), 500):
                chunk = ordered[start : start + 500]
                rows = (
                    (
                        await session.execute(
                            select(Violation.frame_path).where(Violation.frame_path.in_(chunk))
                        )
                    )
                    .scalars()
                    .all()
                )
                referenced.update(path for path in rows if path)
        return referenced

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

    def analysis_progress(self, camera_id: int) -> tuple[int, int | None] | None:
        """Frames analysed and frames expected, for a source that has an end.

        A live camera answers None: it has no total, and "0 of 0" would read as finished.
        """
        entry = self._entries.get(camera_id)
        if entry is None or not getattr(entry.source, "complete_analysis", False):
            return None
        return entry.frame_seq, getattr(entry.source, "total_frames", None)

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

    @staticmethod
    def _sync_health_threshold(entry: _CameraEntry) -> None:
        """Health judges silence with the same number the running check uses.

        Health kept its own fixed threshold while is_running followed the camera's own
        cadence, so the two disagreed in both directions: a window where the API said
        retrying and the badge said ok, and a slow camera called blind while it was still
        delivering frames on time. One number, read from one place.
        """
        if entry.health is not None:
            entry.health.stale_seconds = CameraManager._stale_after(entry)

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
            "alert_queue_depth": self._alert_outbox.pending,
            "degraded": len(entries) > 0 and running == 0,
            # A plant with no cameras and a camera list nobody could read both report
            # `workers: 0`, and only one of them is fine. This is the difference, and a
            # readiness probe or a console that reads `workers` alone must read this too.
            "camera_list": (
                "ok"
                if self._cameras_loaded
                else "unavailable"
                if self._cameras_loaded is False
                else "not_attempted"
            ),
        }

    def note_image_inference(self) -> None:
        """Count a detection the API ran for an uploaded image, outside the camera queue."""
        self._inference.note_external_inference()

    def inference_stats(self) -> dict:
        """The shared model's queue counters, plus per-camera model and wait time.

        These are the numbers a site needs to answer "is the model keeping up?" without a
        profiler: completed inferences, frames dropped because a camera was still busy,
        and for each running camera the model time versus the wait for the model.
        """
        stats = self._inference.stats()
        # The counters survive restarts, so the total needs the period it covers.
        stats["counted_since"] = (
            self._counted_since.isoformat() if self._counted_since is not None else None
        )
        stats["cameras"] = {
            str(cid): {
                "model_ms": round(entry.last_inference_ms, 1),
                "queue_wait_ms": round(entry.last_queue_wait_ms, 1),
                "cycle_ms": round(entry.last_processing_ms, 1),
                "frame_interval_ms": round(entry.frame_interval_seconds * 1000, 1),
            }
            for cid, entry in self._entries.items()
            if self.is_running(cid)
        }
        return stats

    def counts_snapshot(self) -> dict[str, dict]:
        return {
            str(cid): entry.latest_counts
            for cid, entry in self._entries.items()
            if self.is_running(cid)
        }
