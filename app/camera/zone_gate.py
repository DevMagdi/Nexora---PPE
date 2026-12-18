"""How many alerts the work-zone gate threw away, per camera.

The gate is deliberately strict: a PPE detection only counts when its person stands inside
a work zone. That is right, and it is silent - which is the problem this module answers. A
worker whose ground point falls a hair outside a hand-drawn zone raises nothing, the camera
looks calm, and an operator can only conclude the camera sees nothing. Counting the drops
turns that into a number they can act on.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ZoneGateDrop

EMPTY = {"last_hour": 0, "last_day": 0}


async def zone_gate_counts(db: AsyncSession, camera_ids: list[int]) -> dict[int, dict[str, int]]:
    """Dropped PPE detections per camera, for the last hour and the last day."""
    counts = {camera_id: dict(EMPTY) for camera_id in camera_ids}
    if not camera_ids:
        return counts
    now = datetime.now(UTC).replace(tzinfo=None)
    hour_ago = now - timedelta(hours=1)
    day_ago = now - timedelta(days=1)
    statement = (
        select(
            ZoneGateDrop.camera_id,
            func.coalesce(
                func.sum(case((ZoneGateDrop.bucket >= hour_ago, ZoneGateDrop.dropped), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((ZoneGateDrop.bucket >= day_ago, ZoneGateDrop.dropped), else_=0)),
                0,
            ),
        )
        .where(ZoneGateDrop.camera_id.in_(camera_ids), ZoneGateDrop.bucket >= day_ago)
        .group_by(ZoneGateDrop.camera_id)
    )
    for camera_id, last_hour, last_day in (await db.execute(statement)).all():
        counts[camera_id] = {"last_hour": int(last_hour or 0), "last_day": int(last_day or 0)}
    return counts
