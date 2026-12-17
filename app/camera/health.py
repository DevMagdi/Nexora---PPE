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

from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.alerts.arabic import format_drift, format_duration

OK = "ok"
DEGRADED = "degraded"
BLIND = "blind"
OFF = "off"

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
        self.stopped = False

        self._lost = False
        self._lost_at: float | None = None
        self._low_resolution_reported: tuple[int, int] | None = None
        self._drift_reported = False

    # ------------------------------------------------------------------
    # Observations
    # ------------------------------------------------------------------

    def note_frame(self, now: float, width: int, height: int) -> list[HealthEvent]:
        events: list[HealthEvent] = []
        self.frame_at = now
        self.frame_wall_at = datetime.now(UTC).timestamp()
        self.stopped = False
        if self._lost:
            outage = now - (self._lost_at or now)
            self._lost = False
            self._lost_at = None
            events.append(
                HealthEvent(
                    kind="stream_restored",
                    severity=SEVERITY_INFO,
                    message=f"عاد بث الكاميرا بعد انقطاع {format_duration(outage)}.",
                    details={"outage_seconds": round(outage, 1)},
                )
            )
        self.width, self.height = int(width), int(height)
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

    def check(self, now: float) -> list[HealthEvent]:
        """Watchdog tick: has the camera gone quiet?"""
        if self.stopped or self.frame_at is None:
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
                    "تصف المكان. أُوقفت احتساب المخالفات على هذه الكاميرا حتى يؤكد أحد "
                    "الزوايا من جديد."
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

    def mark_stopped(self) -> None:
        """The operator stopped this camera on purpose: not a fault, not an alert."""
        self.stopped = True
        self._lost = False
        self._lost_at = None

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------

    def is_blind(self, now: float) -> bool:
        if self.stopped or self.frame_at is None:
            return False
        return self._lost or (now - self.frame_at) >= self.stale_seconds

    def state(self, now: float) -> str:
        if self.stopped:
            return OFF
        if self.frame_at is None:
            return DEGRADED
        if self.is_blind(now):
            return BLIND
        if self.view_changed or self._low_resolution_reported is not None:
            return DEGRADED
        if self.drift is not None and abs(self.drift) >= self.drift_warn_seconds:
            return DEGRADED
        return OK

    def reasons(self, now: float) -> list[str]:
        found: list[str] = []
        if self.stopped:
            found.append("الكاميرا متوقفة بأمر المشغّل، ولا تُحتسب مخالفاتها الآن.")
            return found
        if self.frame_at is None:
            found.append("لم يصل أي إطار من هذه الكاميرا بعد.")
            return found
        age = now - self.frame_at
        if self.is_blind(now):
            found.append(f"لا يصل فيديو من الكاميرا منذ {format_duration(age)}.")
        if self.view_changed:
            found.append("تغيّرت زاوية التصوير: المناطق المرسومة تحتاج تأكيدًا قبل احتساب المخالفات.")
        if self._low_resolution_reported is not None:
            found.append(
                f"دقة الفيديو {self.width}×{self.height} أقل من المطلوب؛ استخدم البث الرئيسي."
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
