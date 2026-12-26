"""Camera health, stated instead of silent.

A dashboard that looks calm while the camera is blind is the worst failure this product
can have, because the supervisor will trust it. So health is a first-class state with
its own events, and every state change is written down, shown on screen and pushed to
the supervisor's phone.

Four things make a camera unusable, and each one is measured here:

- it stopped sending frames (stream lost / restored),
- it was moved, so the zones drawn on it no longer describe the real area,
- its clock disagrees with the server, so every timestamp in a report is wrong,
- the stream it delivers is too small to detect a person at the distance the site needs.

This module holds no I/O and no asyncio: it takes observations and returns the events
that must be announced. That keeps the transitions testable and keeps the frame loop
from being the only place the rules live.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.alerts.arabic import format_drift, format_duration

OK = "ok"
DEGRADED = "degraded"
BLIND = "blind"
OFF = "off"
# A one-shot source (an uploaded clip) that delivered every frame it had. It is finished on
# purpose, so its silence is not a lost stream and must never be announced as one.
COMPLETED = "completed"

# The visibility window. A camera that keeps producing PPE boxes while person boxes
# collapse has stopped being able to see at distance, and its quiet must not read as a safe
# site. Measured over a window so one odd frame cannot degrade a working camera.
VISIBILITY_WINDOW_FRAMES = 60
VISIBILITY_MIN_UNANCHORED_FRAMES = 30
VISIBILITY_PERSON_AVG = 0.2

SEVERITY_CRITICAL = "critical"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"


@dataclass(frozen=True)
class HealthEvent:
    """One thing that must be announced about a camera."""

    kind: str
    severity: str
    message: str
    details: dict = field(default_factory=dict)


def _iso(moment: float | None) -> str | None:
    if moment is None:
        return None
    return datetime.fromtimestamp(moment, UTC).isoformat()


class HealthTracker:
    """Per-camera health with transition-only events.

    ``now`` is monotonic seconds (what the frame loop already uses); wall-clock values
    are derived for display only.
    """

    def __init__(
        self,
        camera_id: int,
        *,
        stale_seconds: float,
        min_width: int,
        min_height: int,
        drift_warn_seconds: float,
        clock_probe_enabled: bool = True,
    ) -> None:
        self.camera_id = camera_id
        self.stale_seconds = stale_seconds
        self.min_width = min_width
        self.min_height = min_height
        self.drift_warn_seconds = drift_warn_seconds
        self.clock_probe_enabled = clock_probe_enabled

        self.frame_at: float | None = None
        self.frame_wall_at: float | None = None
        self.width: int | None = None
        self.height: int | None = None
        self.view_changed = False
        self.drift: float | None = None
        # When the device was last asked about its clock, and whether it answered. A
        # device that states no clock is not the same as one whose clock agrees.
        self.clock_checked_at: float | None = None
        self.clock_stated = False
        # PPE boxes without a person, frame by frame, and whether that has become a pattern.
        self._visibility: deque[tuple[int, int]] = deque(maxlen=VISIBILITY_WINDOW_FRAMES)
        self.blind_to_persons = False
        self.stopped = False
        self.completed = False

        self._lost = False
        self._lost_at: float | None = None
        # A frame too large to hold: (width, height, max_pixels) while it is the last thing
        # the camera delivered, and the size already announced, so one flood is one event.
        self.oversized: tuple[int, int, int] | None = None
        self._oversized_reported: tuple[int, int] | None = None
        self._low_resolution_reported: tuple[int, int] | None = None
        self._drift_reported = False

    # ------------------------------------------------------------------
    # Observations
    # ------------------------------------------------------------------

    def _resume(self, now: float) -> list[HealthEvent]:
        """Close an open outage, if there is one, and say how long it lasted."""
        if not self._lost:
            return []
        outage = now - (self._lost_at or now)
        self._lost = False
        self._lost_at = None
        return [
            HealthEvent(
                kind="stream_restored",
                severity=SEVERITY_INFO,
                message=f"عاد بث الكاميرا بعد انقطاع {format_duration(outage)}.",
                details={"outage_seconds": round(outage, 1)},
            )
        ]

    def note_frame(self, now: float, width: int, height: int) -> list[HealthEvent]:
        events: list[HealthEvent] = []
        self.frame_at = now
        self.frame_wall_at = datetime.now(UTC).timestamp()
        self.stopped = False
        self.completed = False
        events.extend(self._resume(now))
        self.width, self.height = int(width), int(height)
        # A usable frame clears the oversized state: the site fixed the profile.
        self.oversized = None
        self._oversized_reported = None
        if self.width < self.min_width or self.height < self.min_height:
            if self._low_resolution_reported != (self.width, self.height):
                self._low_resolution_reported = (self.width, self.height)
                events.append(
                    HealthEvent(
                        kind="low_resolution",
                        severity=SEVERITY_WARNING,
                        message=(
                            f"دقة الفيديو الواصلة {self.width}×{self.height}، وهي أقل من "
                            f"{self.min_width}×{self.min_height}. استخدم البث الرئيسي من "
                            "الـDVR: البث الفرعي يصغّر الشخص إلى نحو ثلث حجمه، "
                            "وتقل معه نسبة كشف المخالفات."
                        ),
                        details={"width": self.width, "height": self.height},
                    )
                )
        else:
            self._low_resolution_reported = None
        return events

    def note_oversized_frame(
        self, now: float, width: int, height: int, max_pixels: int
    ) -> list[HealthEvent]:
        """A frame arrived that is too large to hold, so it was refused, not analysed.

        The stream is alive - the camera is delivering - so this is not silence and must not
        read as one, but the consequence is the same as silence: no violation is counted on
        this camera while every frame is refused, so the event is critical, exactly like an
        interrupted stream. It is a configuration the site can fix, and the card says so
        instead of showing a calm camera whose frames are all being thrown away.
        """
        events = self._resume(now)
        self.frame_at = now
        self.frame_wall_at = datetime.now(UTC).timestamp()
        self.stopped = False
        self.completed = False
        self.width, self.height = int(width), int(height)
        self.oversized = (self.width, self.height, int(max_pixels))
        if self._oversized_reported == (self.width, self.height):
            return events
        self._oversized_reported = (self.width, self.height)
        megapixels = self.width * self.height / 1_000_000
        limit = int(max_pixels) / 1_000_000
        events.append(
            HealthEvent(
                kind="frame_too_large",
                severity=SEVERITY_CRITICAL,
                message=(
                    f"الإطار الواصل من الكاميرا {self.width}×{self.height} "
                    f"({megapixels:.1f} ميجابكسل) أكبر من الحد {limit:.1f} ميجابكسل، "
                    "فرُفض ولم يُحلَّل. اضبط دقة البث على البث الرئيسي أو خفّضها؛ "
                    "وفي هذه الأثناء لا تُحتسب مخالفات على هذه الكاميرا."
                ),
                details={
                    "width": self.width,
                    "height": self.height,
                    "pixels": self.width * self.height,
                    "max_pixels": int(max_pixels),
                },
            )
        )
        return events

    def check(self, now: float) -> list[HealthEvent]:
        """Watchdog tick: has the camera gone quiet?"""
        if self.stopped or self.completed or self.frame_at is None:
            return []
        age = now - self.frame_at
        if age >= self.stale_seconds and not self._lost:
            self._lost = True
            self._lost_at = self.frame_at
            return [
                HealthEvent(
                    kind="stream_lost",
                    severity=SEVERITY_CRITICAL,
                    message=(
                        f"لا يصل فيديو من الكاميرا منذ {format_duration(age)}. "
                        "المخالفات في هذه المنطقة لا تُرصد الآن، والصورة في الشاشة ليست حيّة."
                    ),
                    details={"silent_seconds": round(age, 1)},
                )
            ]
        return []

    def note_interruption(self, now: float, reason: str | None = None) -> list[HealthEvent]:
        """The source stopped delivering, said the moment the reader finds out.

        The watchdog only speaks once the silence has gone stale, so a stream that broke and
        came back inside that window - a dropped DVR connection, a switch reboot, a camera
        that reconnects in seconds - left nothing at all in the health history: a site
        reviewing afterwards saw a camera that had always been fine. The read loop knows
        first, so the interruption is recorded there, once per outage, and the first frame
        that arrives closes it with ``stream_restored`` and the length of the gap.

        Marking the outage here is also what keeps the two from doubling up: the watchdog
        reads the same flag and stays quiet for a silence this already announced.
        """
        if self.stopped or self.completed or self._lost:
            return []
        self._lost = True
        self._lost_at = self.frame_at if self.frame_at is not None else now
        return [
            HealthEvent(
                kind="stream_interrupted",
                severity=SEVERITY_CRITICAL,
                message=(
                    "انقطع استقبال الفيديو من الكاميرا؛ تجري محاولة إعادة الاتصال. "
                    "المخالفات في هذه المنطقة لا تُرصد الآن."
                ),
                details={"reason": (reason or "")[:200]},
            )
        ]

    def note_completed(self) -> list[HealthEvent]:
        """The clip that was uploaded finished, and every frame in it was analysed.

        An operator uploads a clip to see what happened; the source exists for that one pass.
        Reporting its end as a critical silence would put a red alarm on a camera nobody asked
        to watch, in the same panel the supervisor reads for real outages.
        """
        if self.completed:
            return []
        self.completed = True
        self._lost = False
        self._lost_at = None
        return [
            HealthEvent(
                kind="stream_completed",
                severity=SEVERITY_INFO,
                message=(
                    "انتهى المقطع المرفوع، واكتمل تحليله. هذا مصدر لمرة واحدة، ولا يُنتظر منه بث حيّ."
                ),
                details={},
            )
        ]

    def note_view(self, changed: bool, fraction: float | None = None) -> list[HealthEvent]:
        if not changed or self.view_changed:
            return []
        self.view_changed = True
        return [
            HealthEvent(
                kind="view_changed",
                severity=SEVERITY_WARNING,
                message=(
                    "تغيّرت زاوية تصوير الكاميرا بشكل واضح، والمناطق المرسومة عليها لم تعد "
                    "تصف المكان. أُوقف احتساب المخالفات على هذه الكاميرا حتى تُؤكَّد "
                    "الزاوية من جديد."
                ),
                details={"changed_fraction": round(fraction, 3) if fraction is not None else None},
            )
        ]

    def confirm_view(self) -> list[HealthEvent]:
        was_changed = self.view_changed
        self.view_changed = False
        if not was_changed:
            return []
        return [
            HealthEvent(
                kind="view_confirmed",
                severity=SEVERITY_INFO,
                message="تم تأكيد زاوية التصوير من جديد، وأصبحت المناطق صالحة للاحتساب.",
                details={},
            )
        ]

    def note_clock(self, drift: float | None) -> list[HealthEvent]:
        """Record what the device said about its clock; None means it said nothing.

        The attempt is recorded either way, because "we never asked", "we asked and the
        device stayed silent" and "the clock agrees" are three different facts and a
        supervisor reading a clean card is entitled to know which one they have.
        """
        self.clock_checked_at = datetime.now(UTC).timestamp()
        self.clock_stated = drift is not None
        self.drift = drift
        if drift is None:
            return []
        if abs(drift) >= self.drift_warn_seconds:
            if self._drift_reported:
                return []
            self._drift_reported = True
            return [
                HealthEvent(
                    kind="clock_drift",
                    severity=SEVERITY_WARNING,
                    message=(
                        f"{format_drift(drift)}. وقت كل مخالفة في التقرير يأتي من الخادم، "
                        "فالتوقيت سيبدو مخالفًا لتوقيت الفيديو على الجهاز حتى تُضبط ساعته."
                    ),
                    details={"drift_seconds": round(drift, 1)},
                )
            ]
        self._drift_reported = False
        return []

    def clock_note(self) -> str | None:
        """What to say when the clock is not a measured fact.

        Null drift used to render as nothing at all, so "no drift" and "never measured"
        looked identical on screen. The screen now carries the difference.
        """
        if self.drift is not None:
            return None
        if not self.clock_probe_enabled:
            return "قياس ساعة الـDVR معطّل في الإعدادات، فلا يمكن الحكم على فرق التوقيت."
        if self.clock_checked_at is None:
            return "لم تُقرأ ساعة الـDVR بعد، فلا يمكن الحكم على فرق التوقيت بينها وبين الخادم."
        return (
            "الجهاز لا يذكر ساعته، فتعذّر قياس فرق التوقيت؛ "
            "توقيت المخالفات في التقرير يأتي من الخادم."
        )

    def note_visibility(self, ppe_without_person: int, persons: int) -> list[HealthEvent]:
        """A camera that keeps seeing PPE but no longer sees people cannot be trusted.

        The PPE boxes prove the model is still running and still finding things at the
        distance it can resolve; the missing person boxes prove it has lost the ability to
        find a person at the distance the site needs. That combination is the silent failure
        this product must not have, so it degrades the camera and says why.
        """
        self._visibility.append((max(0, int(ppe_without_person)), max(0, int(persons))))
        frames = len(self._visibility)
        if frames < VISIBILITY_WINDOW_FRAMES:
            return []
        ppe_frames = sum(1 for ppe, _ in self._visibility if ppe > 0)
        person_average = sum(person for _, person in self._visibility) / frames
        collapsed = (
            ppe_frames >= VISIBILITY_MIN_UNANCHORED_FRAMES
            and person_average < VISIBILITY_PERSON_AVG
        )
        if collapsed and not self.blind_to_persons:
            self.blind_to_persons = True
            return [
                HealthEvent(
                    kind="persons_not_detected",
                    severity=SEVERITY_WARNING,
                    message=(
                        "تُرصد واقيات ومعدات في هذه الكاميرا دون رصد أي شخص، أي أن الكاميرا "
                        "لم تعد تميّز الأشخاص على المسافة المطلوبة. صمت التنبيهات هنا لا "
                        "يعني أن الموقع سليم: استخدم البث الرئيسي أو قرّب الكاميرا أو "
                        "نظّف العدسة."
                    ),
                    details={
                        "window_frames": frames,
                        "frames_with_unanchored_ppe": ppe_frames,
                        "persons_per_frame": round(person_average, 2),
                    },
                )
            ]
        if not collapsed:
            self.blind_to_persons = False
        return []

    def mark_stopped(self) -> None:
        """The operator stopped this camera on purpose: not a fault, not an alert."""
        self.stopped = True
        self._lost = False
        self._lost_at = None

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------

    def is_blind(self, now: float) -> bool:
        if self.stopped or self.completed or self.frame_at is None:
            return False
        return self._lost or (now - self.frame_at) >= self.stale_seconds

    def state(self, now: float) -> str:
        if self.completed:
            return COMPLETED
        if self.stopped:
            return OFF
        if self.frame_at is None:
            return DEGRADED
        if self.is_blind(now):
            return BLIND
        if (
            self.oversized is not None
            or self.blind_to_persons
            or self.view_changed
            or self._low_resolution_reported is not None
        ):
            return DEGRADED
        if self.drift is not None and abs(self.drift) >= self.drift_warn_seconds:
            return DEGRADED
        return OK

    def reasons(self, now: float) -> list[str]:
        found: list[str] = []
        if self.completed:
            found.append(
                "انتهى المقطع المرفوع واكتمل تحليله. هذا مصدر لمرة واحدة، ولا يُنتظر منه بث حيّ."
            )
            return found
        if self.stopped:
            found.append("الكاميرا متوقفة بأمر المشغّل، ولا تُحتسب مخالفاتها الآن.")
            return found
        if self.frame_at is None:
            found.append("لم يصل أي إطار من هذه الكاميرا بعد.")
            return found
        age = now - self.frame_at
        if self.is_blind(now):
            found.append(f"لا يصل فيديو من الكاميرا منذ {format_duration(age)}.")
        if self.blind_to_persons:
            found.append(
                "لا يُرصد أشخاص في هذه الكاميرا في حين تُرصد واقيات ومعدات؛ "
                "صمت التنبيهات هنا لا يعني سلامة الموقع."
            )
        if self.view_changed:
            found.append("تغيّرت زاوية التصوير: المناطق المرسومة تحتاج تأكيدًا قبل احتساب المخالفات.")
        if self._low_resolution_reported is not None:
            found.append(
                f"دقة الفيديو {self.width}×{self.height} أقل من المطلوب؛ استخدم البث الرئيسي."
            )
        if self.oversized is not None:
            width, height, max_pixels = self.oversized
            found.append(
                f"الإطار الواصل {width}×{height} أكبر من الحد "
                f"{int(max_pixels) / 1_000_000:.1f} ميجابكسل؛ رُفض ولم يُحلَّل."
            )
        if self.drift is not None and abs(self.drift) >= self.drift_warn_seconds:
            found.append(f"{format_drift(self.drift)}؛ اضبط ساعة الـDVR.")
        return found

    def snapshot(self, now: float) -> dict:
        age = None if self.frame_at is None else max(0.0, now - self.frame_at)
        return {
            "state": self.state(now),
            "reasons": self.reasons(now),
            "frame_age_seconds": None if age is None else round(age, 1),
            "last_frame_at": _iso(self.frame_wall_at),
            "resolution": (
                {"width": self.width, "height": self.height} if self.width and self.height else None
            ),
            "view_changed": self.view_changed,
            "clock_drift_seconds": None if self.drift is None else round(self.drift, 1),
            "clock_measured": self.drift is not None,
            "clock_note": self.clock_note(),
            "persons_not_detected": self.blind_to_persons,
        }


__all__ = [
    "BLIND",
    "DEGRADED",
    "OFF",
    "OK",
    "SEVERITY_CRITICAL",
    "SEVERITY_INFO",
    "SEVERITY_WARNING",
    "HealthEvent",
    "HealthTracker",
]
