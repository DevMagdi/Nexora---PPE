"""Failed alerts, stated instead of silent.

Every send writes an alert_log row, including the ones that failed with their reason. Nothing
read that table, so a supervisor whose phone was not receiving anything saw a calm screen and
had no way to learn that the channel was broken. This endpoint is the read that was missing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.alerts.channels import delivery_state
from app.alerts.reasons import HANDLER_FAILED
from app.core.auth import require_capability
from app.db.models import AlertLog, Camera, User, Violation
from app.db.session import get_db
from app.schemas.alert_failure import AlertFailure, AlertFailureSummary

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

    def _count(since: datetime, until: datetime | None = None):
        query = select(func.count(AlertLog.id)).where(
            AlertLog.success.is_(False), AlertLog.sent_at >= since
        )
        if until is not None:
            query = query.where(AlertLog.sent_at < until)
        if user.site_id is not None:
            # An account confined to one site sees that site's failures and nobody else's.
            query = (
                query.join(Violation, Violation.id == AlertLog.violation_id)
                .join(Camera, Camera.id == Violation.camera_id)
                .where(Camera.site_id == user.site_id)
            )
        return query

    last_week = await db.scalar(_count(week_ago))
    previous_week = await db.scalar(_count(two_weeks_ago, week_ago))

    recent_query = (
        select(AlertLog, Camera.name)
        .join(Violation, Violation.id == AlertLog.violation_id, isouter=True)
        .join(Camera, Camera.id == Violation.camera_id, isouter=True)
        .where(AlertLog.success.is_(False))
        .order_by(AlertLog.sent_at.desc())
        .limit(limit)
    )
    if user.site_id is not None:
        recent_query = recent_query.where(Camera.site_id == user.site_id)
    rows = (await db.execute(recent_query)).all()

    by_handler: dict[str, int] = {}
    for log, _name in rows:
        by_handler[log.handler_type] = by_handler.get(log.handler_type, 0) + 1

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
                code=log.error_msg or HANDLER_FAILED,
                detail=log.error_detail,
                sent_at=log.sent_at,
                violation_id=log.violation_id,
                camera=name,
            )
            for log, name in rows
        ],
        by_handler=by_handler,
    )
