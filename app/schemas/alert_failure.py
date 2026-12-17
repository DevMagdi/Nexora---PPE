"""A failed alert, as a person reads it."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class AlertFailure(BaseModel):
    id: int
    handler_type: str
    reason: str
    sent_at: datetime
    violation_id: int | None
    camera: str | None


class AlertFailureSummary(BaseModel):
    # Failures in the last seven days, and the same number in the seven before it, so a
    # channel that has just stopped working is visible as a change rather than a total.
    last_7_days: int
    previous_7_days: int
    recent: list[AlertFailure]
    # Channels that failed in the last seven days, with their count.
    by_handler: dict[str, int]
