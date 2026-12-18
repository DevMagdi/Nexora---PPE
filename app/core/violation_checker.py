from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.core.config import settings
from app.core.detector import Detection
from app.core.postprocess import negative_threshold, resolve_ppe_conflicts
from app.core.ppe import PPE_CLASSES, canonical_class_name, sanitize_enabled_classes


def apply_persist_floor(persist_seconds: int, floor_seconds: int) -> int:
    return max(persist_seconds, floor_seconds)


@dataclass
class ViolationEvent:
    camera_id: int
    violation_type: str
    confidence: float
    frame_path: str | None = None
    violation_id: int | None = None
    # The work zone the person stood in, so an alert can name the area instead of
    # sending a supervisor to a numbered camera with no idea where to walk.
    zone: str | None = None
    # When the evidence frame was captured, not when the message was delivered.
    occurred_at: datetime | None = None
    # False when the camera gate is set to unanchored and no person box was found for this
    # detection: the alert has to say so instead of implying the person stood in a zone.
    anchored: bool = True
    # Set when the event is real but something about it could not be done: today, the
    # evidence frame could not be written. A reason code, translated by the screen.
    reason: str | None = None


SUPPRESSED_BY_COOLDOWN = "cooldown"
SUPPRESSED_BY_REARM = "rearm"


@dataclass(frozen=True)
class Suppression:
    """A violation the repeat rules held back.

    Real evidence, no alert sent: the cooldown or the rearm window decided not to tell anyone.
    Counted so an operator can tell a quiet night from a night they were not told about.
    """

    camera_id: int
    rule: str
    reason: str


@dataclass
class _RuleState:
    first_seen: float
    last_seen: float
    last_alert: float = float("-inf")
    # When this rule was last counted as suppressed, per reason, so one held-back incident
    # counts once per cooldown per reason rather than once per processed frame. A rule that
    # moves from the cooldown into the rearm window is two different decisions and is counted
    # as each, not collapsed into the first.
    suppressed_at: dict[str, float] = field(default_factory=dict)
    # When this rule was last seen absent. An incident has to clear before it can alert
    # again, so one person standing in the wrong place for an hour is one alert, not one
    # per cooldown. Without this the supervisor mutes the channel, which is the same as
    # having no alert at all.
    clear_since: float | None = None


class ViolationChecker:
    """Alert only on sustained, explicit model evidence, never on an unseen item.

    Timers are per camera/rule (not identities). A gap or a clean frame resets
    persistence. Counts are detection events, not unique workers or compliance %.
    """

    def __init__(
        self,
        cooldown_seconds: int = 60,
        persist_seconds: int = 8,
        rearm_seconds: int = 0,
    ) -> None:
        self.cooldown_seconds = cooldown_seconds
        self.persist_seconds = persist_seconds
        # 0 keeps the historical behaviour: cooldown alone decides when the next alert
        # may fire. A positive value additionally requires the rule to have cleared.
        self.rearm_seconds = rearm_seconds
        self._states: dict[tuple[int, str], _RuleState] = {}
        # Deliveries that already happened, kept apart from the per-frame evidence state.
        # A camera that stops and starts, or drops a frame and reconnects, is not a new shift:
        # wiping this was how two alerts 45 seconds apart both went out.
        self._delivered: dict[tuple[int, str], float] = {}
        self._pending_suppressions: list[Suppression] = []

    def check(
        self,
        camera_id: int,
        detections: list[Detection],
        enabled_classes: list[str] | None = None,
        supported_negative_rules: frozenset[str] | None = None,
        already_resolved: bool = False,
    ) -> list[ViolationEvent]:
        enabled = sanitize_enabled_classes(enabled_classes)
        if not already_resolved:
            detections = resolve_ppe_conflicts(detections)
        threshold = negative_threshold()
        now = time.monotonic()
        events: list[ViolationEvent] = []
        for key in enabled:
            if supported_negative_rules is not None and key not in supported_negative_rules:
                self._states.pop((camera_id, key), None)
                continue
            negative = PPE_CLASSES[key]["negative"]
            evidence = [
                d
                for d in detections
                if canonical_class_name(d.class_name) == negative
                and d.source == "model"
                and d.confidence >= threshold
            ]
            confidence = max((d.confidence for d in evidence), default=0.0)
            state_key = (camera_id, key)
            state = self._states.get(state_key)
            if not confidence:
                if state:
                    state.first_seen = float("inf")
                    if state.clear_since is None:
                        state.clear_since = now
                continue
            if state is None:
                # Seed the cooldown from the delivery ledger: the evidence has to be rebuilt
                # after a reset, but the fact that we already told someone has not changed.
                state = _RuleState(
                    now, now, last_alert=self._delivered.get(state_key, float("-inf"))
                )
                self._states[state_key] = state
            elif (
                state.first_seen == float("inf")
                or now - state.last_seen > settings.CAMERA_FRAME_STALE_SECONDS
            ):
                state.first_seen = now
            state.last_seen = now
            if now - state.first_seen >= self.persist_seconds:
                blocked = None
                if now - state.last_alert < self.cooldown_seconds:
                    blocked = SUPPRESSED_BY_COOLDOWN
                elif not self._rearmed(state, now):
                    blocked = SUPPRESSED_BY_REARM
                if blocked is not None:
                    self._note_suppression(state_key, blocked, now)
                    continue
                state.last_alert = now
                self._delivered[state_key] = now
                state.clear_since = None
                best = max(evidence, key=lambda d: d.confidence)
                events.append(
                    ViolationEvent(
                        camera_id,
                        negative,
                        confidence,
                        zone=getattr(best, "zone", None),
                        occurred_at=datetime.now(UTC),
                        anchored=getattr(best, "anchored", True),
                    )
                )
        return events

    def _rearmed(self, state: _RuleState, now: float) -> bool:
        if self.rearm_seconds <= 0 or state.last_alert == float("-inf"):
            return True
        return state.clear_since is not None and now - state.clear_since >= self.rearm_seconds

    def _note_suppression(self, key: tuple[int, str], reason: str, now: float) -> None:
        """Count a held-back alert, once per cooldown per camera and rule."""
        state = self._states[key]
        if now - state.suppressed_at.get(reason, float("-inf")) < self.cooldown_seconds:
            return
        state.suppressed_at[reason] = now
        self._pending_suppressions.append(Suppression(key[0], key[1], reason))

    def drain_suppressions(self) -> list[Suppression]:
        """Take the suppressions recorded since the last call; the caller writes them down."""
        pending, self._pending_suppressions = self._pending_suppressions, []
        return pending

    def seed_last_delivery(self, camera_id: int, rule: str, seconds_ago: float) -> None:
        """Remember a delivery from before this process started.

        The manager calls this when a camera comes up, from the newest violation of that camera
        and rule in the database, so a service restart cannot hand out a second alert for an
        incident that was already reported.
        """
        if seconds_ago < 0:
            return
        key = (camera_id, rule)
        at = time.monotonic() - seconds_ago
        if at > self._delivered.get(key, float("-inf")):
            self._delivered[key] = at

    def reset(self, camera_id: int) -> None:
        """Forget the evidence for a camera, never the fact that an alert already went out.

        Called on stop, on every read failure and on every reconnect. Clearing the delivery
        ledger here is what let a restarted camera deliver a second alert inside the cooldown.
        """
        for key in [key for key in self._states if key[0] == camera_id]:
            self._states.pop(key, None)

    def forget(self, camera_id: int) -> None:
        """Forget everything about a camera, delivery ledger included (tests, deletion)."""
        self.reset(camera_id)
        for key in [key for key in self._delivered if key[0] == camera_id]:
            self._delivered.pop(key, None)
