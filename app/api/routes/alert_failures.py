"""Failed alerts, stated instead of silent.

Every send writes an alert_log row, including the ones that failed with their reason. Nothing
read that table, so a supervisor whose phone was not receiving anything saw a calm screen and
had no way to learn that the channel was broken. This endpoint is the read that was missing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.alerts.channels import channel_label, delivery_state
from app.alerts.reasons import HANDLER_FAILED
from app.api.deps import apply_site_scope
from app.alerts.suppression import suppression_counts, suppression_reasons
from app.camera.zone_gate import zone_gate_counts
from app.core.auth import require_capability
from app.db.models import AlertLog, Camera, User, Violation
from app.db.session import get_db
from app.schemas.alert_failure import (
    AlertFailure,
    AlertFailureSummary,
    SuppressedAlerts,
    ZoneGateDrops,
)

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("/failures", response_model=AlertFailureSummary)
async def alert_failures(
    limit: int = Query(20, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("view_alert_failures")),
):
    now = datetime.now(UTC).replace(tzinfo=None)
    week_ago = now - timedelta(days=7)
    two_weeks_ago = now - timedelta(days=14)
    site_confined = user.site_id is not None

    def _base(*entities):
        """Failures, with the camera they belong to when they have one."""
        return (
            select(*entities)
            .join(Violation, Violation.id == AlertLog.violation_id, isouter=True)
            .join(Camera, Camera.id == Violation.camera_id, isouter=True)
        )

    def _confine(query):
        """Confine the rows to the account's own site, plus the rows that name no site at all.

        A failure recorded before a violation existed (nothing saved, queue full) has no
        violation and so no site. Discarding it would hide exactly the rows that say the alert
        was lost, from the officer who would notice. It discloses nothing about another site,
        because it carries none.
        """
        if not site_confined:
            return query
        return query.where(or_(Camera.site_id == user.site_id, AlertLog.violation_id.is_(None)))

    def _count(since: datetime, until: datetime | None = None):
        query = _base(func.count(AlertLog.id)).where(
            AlertLog.success.is_(False), AlertLog.sent_at >= since
        )
        if until is not None:
            query = query.where(AlertLog.sent_at < until)
        return _confine(query)

    # Alerts the zone gate discarded, per camera: geometry, not delivery.
    cameras = (await db.execute(apply_site_scope(select(Camera), user))).scalars().all()
    gate_counts = await zone_gate_counts(db, [camera.id for camera in cameras])
    zone_gate = [
        ZoneGateDrops(
            camera=camera.name,
            last_hour=gate_counts.get(camera.id, {}).get("last_hour", 0),
            last_day=gate_counts.get(camera.id, {}).get("last_day", 0),
        )
        for camera in cameras
        if gate_counts.get(camera.id, {}).get("last_day", 0)
    ]

    # Alerts the repeat rules held back, per camera: a decision, not a delivery.
    camera_ids = [camera.id for camera in cameras]
    held_counts = await suppression_counts(db, camera_ids)
    suppressed = [
        SuppressedAlerts(
            camera=camera.name,
            last_hour=held_counts.get(camera.id, {}).get("last_hour", 0),
            last_day=held_counts.get(camera.id, {}).get("last_day", 0),
        )
        for camera in cameras
        if held_counts.get(camera.id, {}).get("last_day", 0)
    ]
    suppressed_by_reason = await suppression_reasons(db, camera_ids)

    last_week = await db.scalar(_count(week_ago))
    previous_week = await db.scalar(_count(two_weeks_ago, week_ago))

    # The list is the window the header counts. It used to be the newest rows with no window at
    # all, so a header reading "2 in the last 7 days" sat over a list of older failures.
    recent_query = _confine(
        _base(AlertLog, Camera.name).where(
            AlertLog.success.is_(False), AlertLog.sent_at >= week_ago
        )
    )
    rows = (await db.execute(recent_query.order_by(AlertLog.sent_at.desc()).limit(limit))).all()

    # Counted over the whole window, not over the page: above the limit the per-handler numbers
    # would silently under-report what the header claims.
    by_handler_query = _confine(
        _base(AlertLog.handler_type, func.count(AlertLog.id))
        .where(AlertLog.success.is_(False), AlertLog.sent_at >= week_ago)
        .group_by(AlertLog.handler_type)
    )
    by_handler = {
        str(name): int(count) for name, count in (await db.execute(by_handler_query)).all()
    }

    # Counted over the window, like the header: a note that explains the unattributed rows must
    # not disappear because the page happened to start below them.
    unattributed_query = _confine(
        _base(func.count(AlertLog.id)).where(
            AlertLog.success.is_(False),
            AlertLog.sent_at >= week_ago,
            AlertLog.violation_id.is_(None),
        )
    )
    unattributed = int(await db.scalar(unattributed_query) or 0)

    delivery = delivery_state()
    return AlertFailureSummary(
        can_deliver=delivery["can_deliver"],
        configured_channels=delivery["configured_channels"],
        delivery_message=delivery["message"],
        delivery_summary=delivery["summary"],
        last_7_days=int(last_week or 0),
        previous_7_days=int(previous_week or 0),
        recent=[
            AlertFailure(
                id=log.id,
                handler_type=log.handler_type,
                channel=channel_label(log.handler_type),
                code=log.error_msg or HANDLER_FAILED,
                detail=log.error_detail,
                sent_at=log.sent_at,
                violation_id=log.violation_id,
                camera=name,
            )
            for log, name in rows
        ],
        by_handler=by_handler,
        zone_gate=zone_gate,
        suppressed=suppressed,
        suppressed_by_reason=suppressed_by_reason,
        unattributed_count=unattributed,
    )
