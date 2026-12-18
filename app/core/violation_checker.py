from __future__ import annotations

import time
from dataclasses import dataclass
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


@dataclass
class _RuleState:
    first_seen: float
    last_seen: float
    last_alert: float = float("-inf")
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
                state = _RuleState(now, now)
                self._states[state_key] = state
            elif (
                state.first_seen == float("inf")
                or now - state.last_seen > settings.CAMERA_FRAME_STALE_SECONDS
            ):
                state.first_seen = now
            state.last_seen = now
            if (
                now - state.first_seen >= self.persist_seconds
                and now - state.last_alert >= self.cooldown_seconds
                and self._rearmed(state, now)
            ):
                state.last_alert = now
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

    def reset(self, camera_id: int) -> None:
        for key in [key for key in self._states if key[0] == camera_id]:
            self._states.pop(key, None)
