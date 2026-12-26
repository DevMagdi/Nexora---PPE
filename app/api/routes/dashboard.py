from __future__ import annotations

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    apply_portfolio_scope,
    apply_site_scope,
    get_camera_manager,
    in_site_scope,
    stranded_condition,
    zone_scope_condition,
)
from app.core.auth import require_capability
from app.core.escalation_conditions import blocked_condition
from app.core.model_status import detection_state
from app.core.roles import requires_zone
from app.db.models import Camera, Site, User, Violation, utc_now
from app.db.session import get_db
from app.reports.head_states import head_state_window

router = APIRouter(tags=["industrial dashboard"])


@router.get("/dashboard")
async def dashboard(
    request: Request,
    range_key: Literal["24h", "7d"] = Query(default="24h", alias="range"),
    site_id: int | None = Query(default=None, gt=0, le=2_147_483_647),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("view_violations")),
):
    now = utc_now()
    step = timedelta(hours=1) if range_key == "24h" else timedelta(days=1)
    slots = 24 if range_key == "24h" else 7
    end = (
        now.replace(minute=0, second=0, microsecond=0)
        if range_key == "24h"
        else now.replace(hour=0, minute=0, second=0, microsecond=0)
    ) + step
    start = end - slots * step
    # A site-confined account asks about its own site and nothing else, whatever it sends in
    # the query string: the account's site wins over the parameter, so the site count on the
    # dashboard cannot tell a contractor that the installation has other plants.
    scope_site_id = site_id if in_site_scope(user, site_id) else user.site_id
    camera_query = apply_site_scope(select(Camera.id), user)
    camera_query = apply_portfolio_scope(camera_query, user, Camera.site_id)
    if scope_site_id is not None:
        camera_query = camera_query.where(Camera.site_id == scope_site_id)
    camera_ids = list((await db.execute(camera_query)).scalars().all())
    # Scope first, window second: the two are separate questions, and the overdue count below
    # deliberately answers the first one only.
    scope_filters = [Violation.camera_id.in_(camera_ids)]
    # A zone-confined account counts its own zone, not the plant around it.
    if requires_zone(user.role) and (user.zone or "").strip():
        # The same rule the list uses, from the same place: a count that disagreed with the
        # queue beside it is how a supervisor learns to distrust both.
        scope_filters.append(zone_scope_condition(Violation.zone, user.zone.strip()))
    filters = [*scope_filters, Violation.timestamp >= start, Violation.timestamp <= now]
    total = (await db.execute(select(func.count(Violation.id)).where(*filters))).scalar_one()
    open_count = (
        await db.execute(
            select(func.count(Violation.id)).where(*filters, Violation.resolved_at.is_(None))
        )
    ).scalar_one()
    # Overdue is not a window question. An event that fell due at 03:10 is still owed at 15:00,
    # whether the screen is showing 24 hours or 7 days, and a count that reset with the range
    # would tell a supervisor the plant was clear at midnight. This is the one number on the
    # dashboard that ignores the selected period, and the console says so on the card.
    overdue_count = (
        await db.execute(
            select(func.count(Violation.id)).where(
                *scope_filters,
                Violation.resolved_at.is_(None),
                Violation.due_at.is_not(None),
                Violation.due_at < now,
            )
        )
    ).scalar_one()
    # Rows nobody above can take: past due, still open, already at the top of the site chain.
    # The site administrator is the last role inside the plant, so these are late with them and
    # with nobody else. Derived on read, from the chain, so the number cannot go stale.
    stranded_count = (
        await db.execute(
            select(func.count(Violation.id)).where(*scope_filters, stranded_condition(now))
        )
    ).scalar_one()
    acknowledged_overdue_count = (
        await db.execute(
            select(func.count(Violation.id)).where(
                *scope_filters,
                Violation.resolved_at.is_(None),
                Violation.acknowledged_at.is_not(None),
                Violation.due_at.is_not(None),
                Violation.due_at < now,
            )
        )
    ).scalar_one()
    blocked_count = (
        await db.execute(
            select(func.count(Violation.id))
            .select_from(Violation)
            .join(Camera, Camera.id == Violation.camera_id)
            .where(*scope_filters, blocked_condition())
        )
    ).scalar_one()
    breakdown = (
        await db.execute(
            select(Violation.violation_type, func.count(Violation.id))
            .where(*filters)
            .group_by(Violation.violation_type)
        )
    ).all()
    # One exact aggregate query: charts never depend on a capped/paginated event list.
    columns = [
        func.sum(
            case(
                (
                    and_(
                        Violation.timestamp >= start + i * step,
                        Violation.timestamp < start + (i + 1) * step,
                    ),
                    1,
                ),
                else_=0,
            )
        )
        for i in range(slots)
    ]
    counts = (await db.execute(select(*columns).where(*filters))).one()
    # Head states are counted on their own: an uncertain head is not a helmet and is not a
    # violation, and a dashboard that folded it into either would be the false-compliance
    # signal this product refuses. The rate covers counted heads only and is null when nothing
    # could be counted, so a screen has to show "no figure" instead of inventing one.
    heads = await head_state_window(db, camera_ids, start, now)
    manager = get_camera_manager(request)
    snapshots = manager.counts_snapshot()
    live = [
        snapshots.get(str(camera_id), {})
        for camera_id in camera_ids
        if manager.is_running(camera_id)
    ]
    return {
        "range": range_key,
        "from": start.isoformat() + "Z",
        "to": now.isoformat() + "Z",
        # Whether this deployment can detect at all. The Overview states it in one sentence
        # when it cannot, instead of leaving a customer to wonder why a camera count is zero.
        # A state, not an error: every other number on this screen is real either way.
        "detection": detection_state(getattr(request.app.state, "detector", None)),
        "total_events": total,
        "open_events": open_count,
        "resolved_events": total - open_count,
        "overdue_events": overdue_count,
        # Not windowed, like the overdue count beside it: an item does not stop being stranded
        # because the screen is showing seven days instead of one.
        "stranded_events": stranded_count,
        # Owed an escalation with nobody above to take it: a site that needs an account in an
        # empty role, not a queue anybody can work.
        "blocked_events": blocked_count,
        # Taken by a person, still open, past its due time: not a queue problem, a follow-up.
        "acknowledged_overdue_events": acknowledged_overdue_count,
        "total_cameras": len(camera_ids),
        "running_cameras": len(live),
        "sites": (
            await db.execute(
                apply_portfolio_scope(
                    apply_site_scope(select(func.count(Site.id)), user, Site.id),
                    user,
                    Site.id,
                ).where(*([Site.id == scope_site_id] if scope_site_id else []))
            )
        ).scalar_one(),
        "live_people": sum(item.get("person", 0) for item in live),
        "head_states": heads.as_dict(),
        "series": [
            {"timestamp": (start + i * step).isoformat() + "Z", "count": int(counts[i] or 0)}
            for i in range(slots)
        ],
        "breakdown": [
            {"type": name, "count": count}
            for name, count in sorted(breakdown, key=lambda item: (-item[1], item[0]))
        ],
    }
