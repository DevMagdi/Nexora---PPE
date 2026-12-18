"""How many alerts the repeat rules held back, per camera.

The cooldown and the rearm window exist so one person standing in the wrong place for an hour
is one alert, not one per minute. That is right, and it is silent, which is the problem this
module answers: a supervisor looking at a quiet night cannot tell "nothing happened" from "we
decided not to tell you". Counting the suppressions turns the second case into a number.

A suppressed alert is not a delivered one. These counts never enter the delivered totals, the
violation list or the shift report.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AlertSuppression

EMPTY = {"last_hour": 0, "last_day": 0}


async def suppression_counts(db: AsyncSession, camera_ids: list[int]) -> dict[int, dict[str, int]]:
    """Suppressed alerts per camera, for the last hour and the last day."""
    counts = {camera_id: dict(EMPTY) for camera_id in camera_ids}
    if not camera_ids:
        return counts
    now = datetime.now(UTC).replace(tzinfo=None)
    hour_ago = now - timedelta(hours=1)
    day_ago = now - timedelta(days=1)
    statement = (
        select(
            AlertSuppression.camera_id,
            func.coalesce(
                func.sum(
                    case(
                        (AlertSuppression.bucket >= hour_ago, AlertSuppression.suppressed), else_=0
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case((AlertSuppression.bucket >= day_ago, AlertSuppression.suppressed), else_=0)
                ),
                0,
            ),
        )
        .where(AlertSuppression.camera_id.in_(camera_ids), AlertSuppression.bucket >= day_ago)
        .group_by(AlertSuppression.camera_id)
    )
    for camera_id, last_hour, last_day in (await db.execute(statement)).all():
        counts[camera_id] = {"last_hour": int(last_hour or 0), "last_day": int(last_day or 0)}
    return counts


async def suppression_reasons(db: AsyncSession, camera_ids: list[int]) -> dict[str, int]:
    """Suppressed alerts by reason in the last day, so the screen can say which rule held it."""
    if not camera_ids:
        return {}
    day_ago = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
    statement = (
        select(AlertSuppression.reason, func.coalesce(func.sum(AlertSuppression.suppressed), 0))
        .where(AlertSuppression.camera_id.in_(camera_ids), AlertSuppression.bucket >= day_ago)
        .group_by(AlertSuppression.reason)
    )
    return {str(reason): int(total or 0) for reason, total in (await db.execute(statement)).all()}
