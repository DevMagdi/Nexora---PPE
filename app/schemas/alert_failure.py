"""A failed alert, as a person reads it."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class AlertFailure(BaseModel):
    id: int
    handler_type: str
    # The Arabic name of that handler, from the one map the backend owns: a screen that had to
    # translate the key itself kept a second opinion, and it drifted.
    channel: str
    # The code the screen translates. Never the handler's English, never a raw key shown to a
    # person: an unknown code renders an honest Arabic sentence instead.
    code: str
    # The handler's own sentence, for the tooltip and for whoever is debugging the channel.
    detail: str | None
    sent_at: datetime
    violation_id: int | None
    camera: str | None


class AlertFailureSummary(BaseModel):
    # Whether an alert can reach a person at all. A calm dashboard on an installation with no
    # configured channel is the failure this field exists to make impossible.
    can_deliver: bool = True
    configured_channels: list[str] = []
    delivery_message: str | None = None
    # Where alerts do go, counted in Arabic: "قناة واحدة", "قناتان", "3 قنوات".
    delivery_summary: str | None = None
    # Failures in the last seven days, and the same number in the seven before it, so a
    # channel that has just stopped working is visible as a change rather than a total.
    last_7_days: int
    previous_7_days: int
    recent: list[AlertFailure]
    # Channels that failed in the last seven days, with their count.
    by_handler: dict[str, int]
    # Failures recorded before a violation existed carry no site, so a confined account sees
    # them too; the panel says so rather than leaving the reader guessing.
    unattributed_count: int = 0
    # Per camera, PPE detections the zone gate threw away. Not a failure of delivery: a
    # failure of geometry. It belongs on this panel because an operator looking for missing
    # alerts has to be able to tell "the camera sees nothing" from "the zone covers nothing".
    zone_gate: list[ZoneGateDrops] = []
    # Per camera, alerts the cooldown or the rearm window held back. Not a failure of delivery
    # and not a delivered alert: a decision not to tell anyone, which a quiet screen must not
    # be able to hide. Counted separately from every delivered total.
    suppressed: list[SuppressedAlerts] = []
    # Suppressed alerts by reason in the last day: which rule held them back.
    suppressed_by_reason: dict[str, int] = {}


class SuppressedAlerts(BaseModel):
    """Alerts one camera's repeat rules held back, counted rather than silent."""

    camera: str
    last_hour: int
    last_day: int


class ZoneGateDrops(BaseModel):
    """Alerts one camera's work-zone gate discarded, counted rather than silent."""

    camera: str
    last_hour: int
    last_day: int
