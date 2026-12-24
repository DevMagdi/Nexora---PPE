"""A restricted zone: any person standing inside it is an alert.

This is not a PPE rule and it does not go through the PPE gate. A store room, a crane's
slewing area, a chemical store and a cash office are places where being there at all is the
event, so the detector needs no bare head and no missing vest to raise it - a Person box
whose ground point falls inside the polygon is enough.

Three decisions this module makes, and why:

- An ignore zone never silences a restricted zone. The two zones answer different questions
  ("do not count PPE here" and "nobody may be here"), and a drawing mistake that put one
  over the other must not leave a forbidden area that looks watched and is not. The operator
  is told the drawing contradicts itself (``app/core/zones.py: zone_conflicts``); the alert
  still fires.
- A restricted zone carries an optional window (``app/core/zone_windows.py``). Outside it
  the zone is disarmed, so the same polygon can be a shop floor by day and off limits at
  night without anybody redrawing it at the start of every shift.
- The alert is a sustained-presence alert, not a single-frame one: one frame with a person
  box near the boundary is what a false positive looks like. The same persist/cooldown/rearm
  rules as a PPE rule apply, so one person standing in the wrong place is one alert, not one
  per frame, and the supervisor does not mute the channel.

What this module deliberately does not do: identify who the person is. No face recognition,
no badge, no vest colour. The event is a place and a time with a picture, exactly like every
other event the product records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.core.config import settings
from app.core.ppe import canonical_class_name
from app.core.vest_colour import AUTHORISED, UNAUTHORISED, UNDETERMINED, classify
from app.core.violation_checker import ViolationEvent
from app.core.zones import RESTRICTED_ZONE, Zone, ground_point, inside_zone

# The violation type a restricted entry is stored and alerted as. It is not a PPE class, so
# it lives in ``EXTRA_ALERT_TYPES`` (app/core/alert_sounds.py) and in the Arabic label map
# (app/alerts/arabic.py) beside the five PPE rules.
RESTRICTED_VIOLATION_TYPE = "restricted_zone"
# The three verdicts of the vest-colour layer, each its own violation type so the log, the
# report, the filter and the sound can tell them apart without a join.
RESTRICTED_AUTHORISED_TYPE = "restricted_zone_authorized"
RESTRICTED_UNAUTHORISED_TYPE = "restricted_zone_unauthorized"
RESTRICTED_UNDETERMINED_TYPE = "restricted_zone_undetermined"

VERDICT_TYPES = {
    AUTHORISED: RESTRICTED_AUTHORISED_TYPE,
    UNAUTHORISED: RESTRICTED_UNAUTHORISED_TYPE,
    UNDETERMINED: RESTRICTED_UNDETERMINED_TYPE,
}

PERSON_CLASS = "Person"


@dataclass(frozen=True)
class RestrictedEntry:
    """One restricted zone holding at least one person in this frame."""

    zone: str
    confidence: float
    # How many people the frame shows inside the zone. Never used to name anybody; it is
    # what makes an alert for a crew of four read differently from an alert for one person.
    people: int = 1
    # The vest-colour verdict, when the zone names a colour. None means the layer is off for
    # this zone and the entry is reported plainly.
    verdict: str | None = None
    # Why a verdict is undetermined, so the alert can say "too small to read" rather than
    # "unknown".
    reason: str | None = None

    @property
    def violation_type(self) -> str:
        if self.verdict is None:
            return RESTRICTED_VIOLATION_TYPE
        return VERDICT_TYPES[self.verdict]


def armed_zones(zones, moment: datetime | None = None) -> list[Zone]:
    """The restricted zones that are armed right now, window included."""
    armed = []
    for zone in zones:
        if zone.kind != RESTRICTED_ZONE:
            continue
        if zone.window is not None and not zone.window.armed(moment):
            continue
        armed.append(zone)
    return armed


def restricted_entries(
    detections,
    zones,
    frame_width: int,
    frame_height: int,
    moment: datetime | None = None,
    frame=None,
) -> list[RestrictedEntry]:
    """Restricted zones with a person inside, one entry per zone.

    Membership is the person's ground point, the same rule the work-zone gate uses, so a
    person walking past the painted line is not inside the area.

    When the zone names a vest colour, every person inside is classified and the zone takes
    the most serious verdict it holds: one unauthorised person among five authorised ones is
    an unauthorised entry, and an unreadable one is reported as unreadable rather than
    assumed to be either.
    """
    armed = armed_zones(zones, moment)
    if not armed:
        return []
    persons = [d for d in detections if canonical_class_name(d.class_name) == PERSON_CLASS]
    if not persons:
        return []
    points = [
        (
            person,
            ground_point(
                person.x1, person.y1, person.x2, person.y2, frame_width, frame_height
            ),
        )
        for person in persons
    ]
    entries: list[RestrictedEntry] = []
    for zone in armed:
        inside = [person for person, point in points if inside_zone(point, zone.polygon)]
        if not inside:
            continue
        verdict, reason = None, None
        colour = getattr(zone, "vest_colour", None)
        if colour:
            readings = [
                classify(
                    frame,
                    (person.x1, person.y1, person.x2, person.y2),
                    colour,
                    getattr(zone, "vest_tolerance_degrees", None),
                )
                for person in inside
            ]
            verdicts = {reading.verdict for reading in readings}
            if UNAUTHORISED in verdicts:
                verdict = UNAUTHORISED
            elif UNDETERMINED in verdicts:
                verdict = UNDETERMINED
                reason = next((r.reason for r in readings if r.verdict == UNDETERMINED), None)
            else:
                verdict = AUTHORISED
        entries.append(
            RestrictedEntry(
                zone=zone.name or "منطقة محظورة",
                confidence=max(person.confidence for person in inside),
                people=len(inside),
                verdict=verdict,
                reason=reason,
            )
        )
    return entries

@dataclass
class _ZoneState:
    first_seen: float
    last_seen: float
    last_alert: float = float("-inf")
    # An entry has to clear before it can alert again, so one person standing in the wrong
    # place for an hour is one alert and not one per cooldown.
    clear_since: float | None = None


@dataclass
class RestrictedEntryChecker:
    """Alert on sustained presence in an armed restricted zone, once per cooldown.

    Timers are per camera and per zone name, never per person: the product does not track
    identities, so "the same person is still there" and "somebody else walked in" are the
    same observation, and both are the thing a supervisor has to be told about.
    """

    cooldown_seconds: int = 60
    persist_seconds: int = 8
    rearm_seconds: int = 0
    _states: dict[tuple[int, str, str | None], _ZoneState] = field(default_factory=dict)
    # Deliveries that already happened, kept apart from the per-frame evidence state, so a
    # reconnect or a dropped frame does not hand out a second alert inside the cooldown.
    _delivered: dict[tuple[int, str, str | None], float] = field(default_factory=dict)

    def check(
        self,
        camera_id: int,
        entries: list[RestrictedEntry],
        now: float | None = None,
    ) -> list[ViolationEvent]:
        moment = time.monotonic() if now is None else now
        # Keyed by zone and verdict: an authorised entry that was just recorded must not hold
        # back the unauthorised one that follows it. The two are different events with
        # different responses.
        seen = {(entry.zone, entry.verdict): entry for entry in entries}

        for (entry_camera, zone, verdict), state in self._states.items():
            if entry_camera != camera_id or (zone, verdict) in seen:
                continue
            # The zone is armed and empty: the incident has cleared, which is what the
            # rearm window waits for.
            state.first_seen = float("inf")
            if state.clear_since is None:
                state.clear_since = moment

        events: list[ViolationEvent] = []
        for (zone, verdict), entry in seen.items():
            key = (camera_id, zone, verdict)
            state = self._states.get(key)
            if state is None:
                state = _ZoneState(
                    moment, moment, last_alert=self._delivered.get(key, float("-inf"))
                )
                self._states[key] = state
            elif (
                state.first_seen == float("inf")
                or moment - state.last_seen > settings.CAMERA_FRAME_STALE_SECONDS
            ):
                state.first_seen = moment
            state.last_seen = moment
            if moment - state.first_seen < self.persist_seconds:
                continue
            if moment - state.last_alert < self.cooldown_seconds:
                continue
            if not self._rearmed(state, moment):
                continue
            state.last_alert = moment
            self._delivered[key] = moment
            state.clear_since = None
            events.append(
                ViolationEvent(
                    camera_id=camera_id,
                    violation_type=entry.violation_type,
                    confidence=entry.confidence,
                    zone=zone,
                    occurred_at=datetime.now(UTC),
                    reason=entry.reason,
                )
            )
        return events

    def _rearmed(self, state: _ZoneState, now: float) -> bool:
        if self.rearm_seconds <= 0 or state.last_alert == float("-inf"):
            return True
        return state.clear_since is not None and now - state.clear_since >= self.rearm_seconds

    def seed_last_delivery(
        self, camera_id: int, zone: str, seconds_ago: float, verdict: str | None = None
    ) -> None:
        """Carry the cooldown across a restart of the process.

        The evidence window still has to be rebuilt from live frames; only the fact that
        somebody was already told has to survive, or a restart re-alerts an incident the
        supervisor has already walked over to.
        """
        if seconds_ago < 0:
            return
        key = (camera_id, zone, verdict)
        at = time.monotonic() - seconds_ago
        if at > self._delivered.get(key, float("-inf")):
            self._delivered[key] = at

    def reset(self, camera_id: int) -> None:
        """Forget the evidence for a camera, never the fact that an alert already went out."""
        for key in [key for key in self._states if key[0] == camera_id]:
            self._states.pop(key, None)

    def forget(self, camera_id: int) -> None:
        self.reset(camera_id)
        for key in [key for key in self._delivered if key[0] == camera_id]:
            self._delivered.pop(key, None)


__all__ = [
    "PERSON_CLASS",
    "RESTRICTED_AUTHORISED_TYPE",
    "RESTRICTED_UNAUTHORISED_TYPE",
    "RESTRICTED_UNDETERMINED_TYPE",
    "RESTRICTED_VIOLATION_TYPE",
    "VERDICT_TYPES",
    "RestrictedEntry",
    "RestrictedEntryChecker",
    "armed_zones",
    "restricted_entries",
]
