from __future__ import annotations

import csv
import io
import time
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, case, false, func, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    DbId,
    apply_portfolio_scope,
    apply_site_scope,
    apply_zone_scope,
    zone_visible,
)
from app.core.alert_sounds import EXTRA_ALERT_TYPES
from app.core.auth import require_capability
from app.core.config import settings
from app.core.escalation_conditions import blocked_condition
from app.core.logging import get_logger
from app.core.ppe import PPE_CLASSES
from app.core.rate_limit import enforce_heavy_limit, get_client_ip
from app.core.roles import ROLE_LABELS, can, requires_portfolio
from app.core.violation_lifecycle import (
    STARTING_ROLE,
    due_at_for,
    is_overdue,
    may_close,
    minutes_overdue,
    role_names,
    severity_for,
    status_of,
    stranded_role_names,
)
from app.db.audit import add_audit_event, hash_identifier, record_read_event
from app.db.models import AlertSuppression, Camera, User, Violation, utc_now
from app.db.session import get_db
from app.schemas.violation import (
    ViolationCloseRequest,
    ViolationListResponse,
    ViolationQueueResponse,
    ViolationReopenRequest,
    ViolationResponse,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/violations", tags=["violations"])

# How many examples a supervisor's screen gets beside each exact count. The counts are the
# answer; the lists are the first page of it.
QUEUE_LIST_LIMIT = 50

# How long this one read may take in the database before PostgreSQL cancels it. A screen that
# hangs is the worst answer the product can give: the client times out, nothing is written to
# the access log, and whoever looks next has no evidence at all. Five seconds is far above the
# 0.7 s this answers in on a table of 200,000 violations and far below anyone's patience.
QUEUE_STATEMENT_TIMEOUT_MS = 5_000
QUEUE_LOCK_TIMEOUT_MS = 2_000
# A stage slower than this is logged as a warning with its own name, so the next occurrence
# says which query stalled instead of "the screen is slow".
QUEUE_SLOW_STAGE_MS = 1_000


class _StageTimer:
    """Where a slow queue answer stopped, in the log, stage by stage.

    The entry line matters as much as the rest: a request that never completes leaves exactly
    one trace, and it has to name the last stage that finished.
    """

    def __init__(self, name: str, **fields) -> None:
        self.name = name
        self.fields = fields
        self.started = time.monotonic()
        self.last = self.started
        logger.info("%s entered %s", name, fields)

    async def done(self, stage: str) -> None:
        moment = time.monotonic()
        took_ms = int((moment - self.last) * 1000)
        total_ms = int((moment - self.started) * 1000)
        self.last = moment
        if took_ms >= QUEUE_SLOW_STAGE_MS:
            logger.warning(
                "%s stage %s took %d ms (total %d ms)", self.name, stage, took_ms, total_ms
            )
        else:
            logger.info("%s stage %s %d ms (total %d ms)", self.name, stage, took_ms, total_ms)


async def _bound_this_request(db: AsyncSession) -> None:
    """Put a ceiling on this request's database work, on the server that can enforce it.

    A read waiting on a lock, or a plan that degrades on a table nobody expected, has to come
    back as a reason rather than as silence. PostgreSQL cancels the statement from its own
    side; SQLite is a single file with no lock waits worth bounding.
    """
    if db.get_bind().dialect.name != "postgresql":
        return
    try:
        await db.execute(text(f"SET LOCAL statement_timeout = {QUEUE_STATEMENT_TIMEOUT_MS}"))
        await db.execute(text(f"SET LOCAL lock_timeout = {QUEUE_LOCK_TIMEOUT_MS}"))
    except Exception as exc:  # a guard that cannot be set must not fail the read
        logger.warning("queue: could not set the statement timeout (%s)", type(exc).__name__)


def _is_statement_timeout(exc: DBAPIError) -> bool:
    original = getattr(exc, "orig", None)
    name = type(original).__name__ if original is not None else ""
    return (
        name in {"QueryCanceledError", "LockNotAvailableError"}
        or "statement timeout" in str(exc).lower()
        or "canceling statement" in str(exc).lower()
    )


def _to_naive_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _lifecycle_state(v: Violation) -> dict:
    """The violation's lifecycle, as one object, for the before/after halves of an audit row."""
    return {
        "status": status_of(v.acknowledged_at, v.resolved_at),
        "severity": v.severity,
        "due_at": _iso(v.due_at),
        "acknowledged_at": _iso(v.acknowledged_at),
        "acknowledged_by": v.acknowledged_by,
        "owner_user_id": v.owner_user_id,
        "responsible_role": v.responsible_role,
        "escalated_at": _iso(v.escalated_at),
        "escalated_to_role": v.escalated_to_role,
        "resolved_at": _iso(v.resolved_at),
        "closed_by": v.closed_by,
        "action_taken": v.action_taken,
        "closure_evidence": v.closure_evidence,
    }


def _effective_due_at(v: Violation) -> datetime | None:
    """The due time, derived when the row does not carry one.

    A row written before the column existed, or by a path that bypassed the ORM, still has a
    due time: it is the one its severity implies. Answering None would make it look like a
    violation nobody ever had to close.
    """
    if v.due_at is not None:
        return v.due_at
    severity = v.severity or severity_for(v.violation_type)
    return due_at_for(severity, v.timestamp)


async def _suppression_counts(db: AsyncSession, violation_ids: list[int]) -> dict[int, int]:
    """How many alerts were held back for each of these violations, in one query.

    One query for the page rather than one per row: the console marks a row, it does not open
    a second request per violation to find out.
    """
    ids = [violation_id for violation_id in violation_ids if violation_id is not None]
    if not ids:
        return {}
    rows = await db.execute(
        select(
            AlertSuppression.violation_id,
            func.sum(AlertSuppression.suppressed),
        )
        .where(AlertSuppression.violation_id.in_(ids))
        .group_by(AlertSuppression.violation_id)
    )
    return {
        violation_id: int(total) for violation_id, total in rows.all() if violation_id is not None
    }


def _to_response(
    v: Violation,
    names: dict[int, str] | None = None,
    *,
    now: datetime | None = None,
    viewer_role: str | None = None,
    viewer_id: int | None = None,
    suppressed_alerts: int | None = None,
) -> ViolationResponse:
    names = names or {}
    moment = now or utc_now()
    due_at = _effective_due_at(v)
    frame_url = f"/frames/{v.frame_path}" if v.frame_path else None
    responsible_role = v.responsible_role or STARTING_ROLE
    return ViolationResponse(
        id=v.id,
        camera_id=v.camera_id,
        violation_type=v.violation_type,
        zone=v.zone,
        # The console needs to tell "no zone" from "zone not shown": one is a row outside the
        # polygons, the other is a field it failed to render.
        outside_zones=not (v.zone or "").strip(),
        # The same function the close route uses, so the button and the API cannot disagree. The
        # console used to compare the catalogue's levels in TypeScript against responsible_role,
        # which is the close rule written a second time in another language.
        closeable=(
            # Both halves of the same question, and both from the server: the capability the route
            # checks first, then the ownership rule it checks second. An auditor reads everything
            # and closes nothing; a supervisor closes what has not climbed past them.
            can(viewer_role, "resolve_violations")
            and may_close(
                viewer_role,
                responsible_role,
                owner_user_id=v.owner_user_id,
                user_id=viewer_id,
            )
            if viewer_role is not None
            else None
        ),
        confidence=v.confidence,
        timestamp=v.timestamp,
        resolved_at=v.resolved_at,
        is_resolved=v.resolved_at is not None,
        frame_path=v.frame_path,
        frame_url=frame_url,
        status=status_of(v.acknowledged_at, v.resolved_at),
        severity=v.severity or severity_for(v.violation_type),
        due_at=due_at,
        is_overdue=is_overdue(due_at, v.resolved_at, moment),
        minutes_overdue=minutes_overdue(due_at, moment),
        acknowledged_at=v.acknowledged_at,
        acknowledged_by=v.acknowledged_by,
        acknowledged_by_name=names.get(v.acknowledged_by) if v.acknowledged_by else None,
        owner_user_id=v.owner_user_id,
        owner_name=names.get(v.owner_user_id) if v.owner_user_id else None,
        responsible_role=responsible_role,
        responsible_role_label=ROLE_LABELS.get(responsible_role),
        escalated_at=v.escalated_at,
        escalated_to_role=v.escalated_to_role,
        escalated_to_role_label=(
            ROLE_LABELS.get(v.escalated_to_role) if v.escalated_to_role else None
        ),
        closed_by=v.closed_by,
        closed_by_name=names.get(v.closed_by) if v.closed_by else None,
        action_taken=v.action_taken,
        closure_evidence=v.closure_evidence,
        suppressed_alerts=suppressed_alerts,
    )


async def _names_for(db: AsyncSession, violations: list[Violation]) -> dict[int, str]:
    """The account names behind the ids on these rows, in one query.

    A closure has to name the person who did it, and an id is not a name to the safety manager
    reading the record. One query for the page, not one per row.
    """
    ids = {
        value
        for v in violations
        for value in (v.acknowledged_by, v.owner_user_id, v.closed_by)
        if value
    }
    if not ids:
        return {}
    rows = (await db.execute(select(User.id, User.username).where(User.id.in_(ids)))).all()
    return {row[0]: row[1] for row in rows}


def _apply_filters(q, camera_id, violation_type, from_dt, to_dt, site_id=None, event_status="all"):
    if from_dt and to_dt and _to_naive_utc(from_dt) > _to_naive_utc(to_dt):
        raise HTTPException(status_code=422, detail="The start time must not be after the end time")
    if violation_type is not None and violation_type not in {
        rule["negative"] for rule in PPE_CLASSES.values()
    } | set(EXTRA_ALERT_TYPES):
        raise HTTPException(status_code=422, detail="Unsupported industrial violation type")
    if site_id is not None:
        q = q.where(Camera.site_id == site_id)
    if event_status == "open":
        q = q.where(Violation.resolved_at.is_(None))
    elif event_status == "resolved":
        q = q.where(Violation.resolved_at.is_not(None))
    if camera_id is not None:
        q = q.where(Violation.camera_id == camera_id)
    if violation_type is not None:
        q = q.where(Violation.violation_type == violation_type)
    if from_dt is not None:
        q = q.where(Violation.timestamp >= _to_naive_utc(from_dt))
    if to_dt is not None:
        q = q.where(Violation.timestamp <= _to_naive_utc(to_dt))
    return q


def _spreadsheet_safe(value):
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value


@router.get("", response_model=ViolationListResponse)
async def list_violations(
    camera_id: int | None = Query(None, gt=0, le=2_147_483_647),
    site_id: int | None = Query(None, gt=0, le=2_147_483_647),
    event_status: Literal["all", "open", "resolved"] = Query("all", alias="status"),
    violation_type: str | None = Query(None),
    from_dt: datetime | None = Query(None, alias="from"),
    to_dt: datetime | None = Query(None, alias="to"),
    page: int = Query(1, ge=1, le=1_000_000),
    page_size: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("view_violations")),
):
    q = select(Violation).join(Camera, Camera.id == Violation.camera_id)
    q = q.order_by(Violation.timestamp.desc(), Violation.id.desc())
    q = _apply_filters(q, camera_id, violation_type, from_dt, to_dt, site_id, event_status)
    q = apply_site_scope(q, user)
    q = apply_portfolio_scope(q, user, Camera.site_id)
    q = apply_zone_scope(q, user, Violation.zone)

    count_q = select(func.count()).select_from(q.subquery())
    total = (await db.execute(count_q)).scalar_one()
    q = q.offset((page - 1) * page_size).limit(page_size)
    items = list((await db.execute(q)).scalars().all())
    names = await _names_for(db, items)
    suppressed = await _suppression_counts(db, [v.id for v in items])
    moment = utc_now()
    return ViolationListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=[
            _to_response(
                v,
                names,
                now=moment,
                viewer_role=user.role,
                viewer_id=user.id,
                suppressed_alerts=suppressed.get(v.id, 0),
            )
            for v in items
        ],
    )


@router.get("/queue", response_model=ViolationQueueResponse)
async def violation_queue(
    site_id: int | None = Query(None, gt=0, le=2_147_483_647),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("view_violations")),
):
    """The supervisor's own list: what is open, what is late, and what is theirs to close.

    Three questions, three answers, all from the same scope as the violations list. "Waiting on
    me" is not "assigned to me": it is everything whose current owner role this account can
    close - their own queue plus everything below them - because a supervisor who can close an
    unowned open event is the person it is waiting on, whether or not anybody pressed assign.

    Every read here is bounded and every stage is logged. A screen that spins for ever is the
    worst answer this endpoint can give, so the database is told how long it may take and the
    log names the stage that finished last if it ever does.
    """
    try:
        return await _queue_payload(db, user, site_id)
    except HTTPException:
        raise
    except DBAPIError as exc:
        if _is_statement_timeout(exc):
            logger.warning(
                "violations.queue: the database cancelled the read after %d ms",
                QUEUE_STATEMENT_TIMEOUT_MS,
            )
            raise HTTPException(
                status_code=503,
                detail="The database did not answer this read in time; try again",
            ) from exc
        raise


async def _queue_payload(
    db: AsyncSession, user: User, site_id: int | None
) -> ViolationQueueResponse:
    now = utc_now()
    await _bound_this_request(db)
    stage = _StageTimer("violations.queue", user_id=user.id, site_id=site_id)

    base = select(Violation).join(Camera, Camera.id == Violation.camera_id)
    base = base.where(Violation.resolved_at.is_(None))
    base = apply_site_scope(base, user)
    base = apply_portfolio_scope(base, user, Camera.site_id)
    base = apply_zone_scope(base, user, Violation.zone)
    if site_id is not None:
        base = base.where(Camera.site_id == site_id)

    overdue_filter = and_(Violation.due_at.is_not(None), Violation.due_at < now)
    # "Waiting on me" is the rows assigned to my role, plus the ones assigned to nobody.
    #
    # It used to be "every open row at or below my level", which reads as a summons for the most
    # senior role: a site administrator was told two violations were waiting on them when both
    # sat with the officer who could act on them. Being able to close a row is not the same as
    # being the person it is waiting on. The unowned rows are the exception, because a row with
    # no responsible role is genuinely nobody's - it is the row that needs somebody to pick it up.
    # An account that cannot close anything has nothing waiting on it, whatever its level: the
    # auditor reads the queue and is told nothing is theirs, which is the truth.
    can_close = can(user.role, "resolve_violations")
    mine_names = role_names(user.role) if can_close else ()
    unowned = func.trim(func.coalesce(Violation.responsible_role, "")) == ""
    stored_role = func.lower(func.trim(func.coalesce(Violation.responsible_role, "")))
    mine = or_(stored_role.in_(mine_names), unowned) if can_close else false()

    # One aggregate query, not five. Five counts is five round trips to a database that may be
    # on the far side of a container network, and every one of them is a chance to stall. All
    # the counts are sums over the same rows, so they cannot disagree with each other either.
    # The conditions are written against the subquery's own columns: an expression on the ORM
    # entity would put the table beside the subquery instead of inside it, and a cartesian
    # product is exactly the kind of plan that takes minutes without saying why.
    scoped = base.subquery()
    overdue_in_scope = and_(scoped.c.due_at.is_not(None), scoped.c.due_at < now)
    # Somebody took this and is not finishing it. A different failure from an unowned row that
    # nobody has picked up, and it is the manager's to chase rather than the sweep's to reassign.
    acknowledged_overdue_in_scope = and_(
        scoped.c.acknowledged_at.is_not(None),
        scoped.c.due_at.is_not(None),
        scoped.c.due_at < now,
    )
    unowned_in_scope = func.trim(func.coalesce(scoped.c.responsible_role, "")) == ""
    if can_close:
        mine_in_scope = or_(
            func.lower(func.trim(func.coalesce(scoped.c.responsible_role, ""))).in_(mine_names),
            unowned_in_scope,
        )
    else:
        mine_in_scope = false()
    # Past due, still open, and already at the top of the site chain: nobody above can take
    # these, so they are late with the site administrator and with nobody else. The role list
    # comes from the chain, not from a column, so this cannot disagree with the escalation.
    stranded_in_scope = and_(
        scoped.c.due_at.is_not(None),
        scoped.c.due_at < now,
        func.lower(func.trim(func.coalesce(scoped.c.responsible_role, ""))).in_(
            stranded_role_names()
        ),
    )

    def _count_of(condition):
        return func.sum(case((condition, 1), else_=0))

    aggregate = select(
        func.count(scoped.c.id),
        _count_of(overdue_in_scope),
        _count_of(scoped.c.acknowledged_at.is_(None)),
        _count_of(scoped.c.escalated_at.is_not(None)),
        _count_of(mine_in_scope),
        _count_of(stranded_in_scope),
        _count_of(acknowledged_overdue_in_scope),
    ).select_from(scoped)
    blocked_in_scope = (
        await db.execute(
            select(func.count()).select_from(base.where(blocked_condition()).subquery())
        )
    ).scalar_one()
    row = (await db.execute(aggregate)).one()
    counts = {
        "open": int(row[0] or 0),
        "overdue": int(row[1] or 0),
        "unacknowledged": int(row[2] or 0),
        "escalated": int(row[3] or 0),
        "waiting_on_me": int(row[4] or 0),
        "stranded": int(row[5] or 0),
        "blocked": int(blocked_in_scope or 0),
        "acknowledged_overdue": int(row[6] or 0),
    }
    await stage.done("counts")

    def page(*filters):
        return (
            base.where(*filters)
            # A row with no due time sorts last rather than first: it is a record from before
            # this column existed, not the most urgent thing on the screen.
            .order_by(Violation.due_at.is_(None), Violation.due_at.asc(), Violation.timestamp.asc())
            .limit(QUEUE_LIST_LIMIT)
        )

    overdue_rows = list((await db.execute(page(overdue_filter))).scalars().all())
    await stage.done("overdue")
    mine_rows = list((await db.execute(page(mine))).scalars().all())
    await stage.done("mine")
    open_rows = list((await db.execute(page())).scalars().all())
    await stage.done("open")
    # Past due with nobody above them to take the row: the sweep cannot move these, so they are
    # the site administrator's configuration problem rather than anybody's queue.
    blocked_rows = list((await db.execute(page(blocked_condition()))).scalars().all())
    await stage.done("blocked")
    acknowledged_overdue_rows = list(
        (
            await db.execute(
                page(
                    and_(
                        Violation.acknowledged_at.is_not(None),
                        Violation.due_at.is_not(None),
                        Violation.due_at < now,
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    await stage.done("acknowledged_overdue")

    stranded_rows = list(
        (
            await db.execute(
                page(
                    and_(
                        Violation.due_at.is_not(None),
                        Violation.due_at < now,
                        func.lower(func.trim(func.coalesce(Violation.responsible_role, ""))).in_(
                            stranded_role_names()
                        ),
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    await stage.done("stranded")
    names = await _names_for(
        db,
        [
            *overdue_rows,
            *mine_rows,
            *open_rows,
            *stranded_rows,
            *blocked_rows,
            *acknowledged_overdue_rows,
        ],
    )
    await stage.done("names")
    return ViolationQueueResponse(
        now=now,
        counts=counts,
        overdue=[
            _to_response(v, names, now=now, viewer_role=user.role, viewer_id=user.id)
            for v in overdue_rows
        ],
        waiting_on_me=[
            _to_response(v, names, now=now, viewer_role=user.role, viewer_id=user.id)
            for v in mine_rows
        ],
        open=[
            _to_response(v, names, now=now, viewer_role=user.role, viewer_id=user.id)
            for v in open_rows
        ],
        stranded=[
            _to_response(v, names, now=now, viewer_role=user.role, viewer_id=user.id)
            for v in stranded_rows
        ],
        blocked=[
            _to_response(v, names, now=now, viewer_role=user.role, viewer_id=user.id)
            for v in blocked_rows
        ],
        acknowledged_overdue=[
            _to_response(v, names, now=now, viewer_role=user.role, viewer_id=user.id)
            for v in acknowledged_overdue_rows
        ],
    )


@router.get("/export")
async def export_violations(
    request: Request,
    camera_id: int | None = Query(None, gt=0, le=2_147_483_647),
    site_id: int | None = Query(None, gt=0, le=2_147_483_647),
    event_status: Literal["all", "open", "resolved"] = Query("all", alias="status"),
    violation_type: str | None = Query(None),
    from_dt: datetime | None = Query(None, alias="from"),
    to_dt: datetime | None = Query(None, alias="to"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("export_data")),
):
    q = select(Violation).join(Camera, Camera.id == Violation.camera_id)
    q = q.order_by(Violation.timestamp.desc(), Violation.id.desc())
    q = _apply_filters(q, camera_id, violation_type, from_dt, to_dt, site_id, event_status)
    q = apply_site_scope(q, user)
    q = apply_portfolio_scope(q, user, Camera.site_id)
    q = apply_zone_scope(q, user, Violation.zone)
    limit = settings.EXPORT_MAX_ROWS
    matched = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    if matched > limit:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Export limited to {limit} rows; these filters match {matched}. "
                "Narrow the date range or add a site or camera filter."
            ),
        )
    await enforce_heavy_limit("violations.export", user.id, limit=10)
    violations = list((await db.execute(q)).scalars().all())
    names = await _names_for(db, violations)
    moment = utc_now()

    output = io.StringIO()
    writer = csv.writer(output)
    # The closure columns are in the export because the export is the copy that leaves the
    # building: a sheet that says "resolved" with no name and no action is the record this
    # whole lifecycle exists to stop being possible.
    writer.writerow(
        [
            "id",
            "camera_id",
            "violation_type",
            "zone",
            "confidence",
            "timestamp",
            "severity",
            "status",
            "due_at",
            "overdue",
            "acknowledged_at",
            "acknowledged_by",
            "owner",
            "responsible_role",
            "escalated_at",
            "escalated_to_role",
            "resolved_at",
            "closed_by",
            "action_taken",
            "closure_evidence",
            "frame_path",
        ]
    )
    for violation in violations:
        due_at = _effective_due_at(violation)
        writer.writerow(
            [
                violation.id,
                violation.camera_id,
                _spreadsheet_safe(violation.violation_type),
                _spreadsheet_safe(violation.zone or ""),
                violation.confidence,
                violation.timestamp,
                violation.severity or severity_for(violation.violation_type),
                status_of(violation.acknowledged_at, violation.resolved_at),
                due_at,
                "yes" if is_overdue(due_at, violation.resolved_at, moment) else "no",
                violation.acknowledged_at,
                _spreadsheet_safe(
                    names.get(violation.acknowledged_by, "") if violation.acknowledged_by else ""
                ),
                _spreadsheet_safe(
                    names.get(violation.owner_user_id, "") if violation.owner_user_id else ""
                ),
                violation.responsible_role or STARTING_ROLE,
                violation.escalated_at,
                violation.escalated_to_role or "",
                violation.resolved_at,
                _spreadsheet_safe(
                    names.get(violation.closed_by, "") if violation.closed_by else ""
                ),
                _spreadsheet_safe(violation.action_taken or ""),
                _spreadsheet_safe(violation.closure_evidence or ""),
                _spreadsheet_safe(violation.frame_path or ""),
            ]
        )

    # An export is a copy of the record leaving the building; it is written down who took it.
    await record_read_event(
        "violations.exported",
        db,
        actor_user_id=user.id,
        target_type="violation",
        target_id=None,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={
            "rows": len(violations),
            "camera_id": camera_id,
            "site_id": site_id,
            "status": event_status,
            "violation_type": violation_type,
        },
    )

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename=violations.csv",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


async def _get_scoped_violation(
    violation_id: DbId, db: AsyncSession, user: User, *, for_update: bool = False
) -> Violation:
    if for_update:
        # Two supervisors acknowledging at the same instant both read an unacknowledged row
        # and both wrote. The row lock is the same mechanism the audit chain head uses: the
        # second request waits, then sees the first one's acknowledgement and is refused.
        violation = (
            await db.execute(
                select(Violation).where(Violation.id == violation_id).with_for_update()
            )
        ).scalar_one_or_none()
    else:
        violation = await db.get(Violation, violation_id)
    if violation is None:
        raise HTTPException(status_code=404, detail="Violation not found")
    camera = await db.get(Camera, violation.camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Violation not found")
    if user.site_id is not None and camera.site_id != user.site_id:
        # Same answer as a missing row: an out-of-scope violation must not be
        # distinguishable from one that does not exist.
        raise HTTPException(status_code=404, detail="Violation not found")
    if not zone_visible(user, violation.zone):
        raise HTTPException(status_code=404, detail="Violation not found")
    if requires_portfolio(user.role):
        # The same rule the reports path applies to a site, applied to the site this violation
        # belongs to: a portfolio owner reads its own sites and no others, by id included.
        from app.api.deps import require_scoped_site

        await require_scoped_site(camera.site_id, db, user)
    return violation


@router.get("/{violation_id}", response_model=ViolationResponse)
async def get_violation(
    violation_id: DbId,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("view_violations")),
):
    violation = await _get_scoped_violation(violation_id, db, user)
    suppressed = await _suppression_counts(db, [violation.id])
    return _to_response(
        violation,
        await _names_for(db, [violation]),
        viewer_role=user.role,
        viewer_id=user.id,
        suppressed_alerts=suppressed.get(violation.id, 0),
    )


@router.post("/{violation_id}/acknowledge", response_model=ViolationResponse)
async def acknowledge_violation(
    violation_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("resolve_violations")),
):
    """Somebody has seen it and is taking it. The clock does not stop; the owner becomes a name.

    Acknowledging claims the violation: the account becomes its owner and its role's queue
    holds it. A second account acknowledging the same row is refused rather than overwriting
    the first, because "when it was acknowledged" is a fact about the record, not a latest-write
    field.
    """
    violation = await _get_scoped_violation(violation_id, db, user, for_update=True)
    if violation.resolved_at is not None:
        raise HTTPException(status_code=409, detail="This violation is already closed")
    if not may_close(
        user.role,
        violation.responsible_role,
        owner_user_id=violation.owner_user_id,
        user_id=user.id,
    ):
        raise HTTPException(status_code=403, detail=_ownership_refusal(violation))
    if violation.acknowledged_at is not None:
        if violation.acknowledged_by == user.id:
            return _to_response(
                violation,
                await _names_for(db, [violation]),
                viewer_role=user.role,
                viewer_id=user.id,
            )
        raise HTTPException(
            status_code=409,
            detail="Another account has already acknowledged this violation",
        )

    before = _lifecycle_state(violation)
    violation.acknowledged_at = utc_now()
    violation.acknowledged_by = user.id
    violation.owner_user_id = user.id
    camera = await db.get(Camera, violation.camera_id)
    await add_audit_event(
        db,
        "violation.acknowledged",
        actor_user_id=user.id,
        target_type="violation",
        target_id=violation.id,
        ip_hash=hash_identifier(get_client_ip(request)),
        # Stamped with the violation's site: a site-scoped reader filters on the column, and
        # these two events are exactly what that reader most needs to see.
        site_id=camera.site_id if camera is not None else None,
        details={
            "camera_id": violation.camera_id,
            "before": before,
            "after": _lifecycle_state(violation),
        },
    )
    await db.commit()
    await db.refresh(violation)
    return _to_response(
        violation, await _names_for(db, [violation]), viewer_role=user.role, viewer_id=user.id
    )


def _ownership_refusal(violation: Violation) -> str:
    role = violation.responsible_role or STARTING_ROLE
    label = ROLE_LABELS.get(role, role)
    return (
        f"This violation is with {label} ({role}) since it passed its due time; "
        "closing or acknowledging it is theirs"
    )


@router.post("/{violation_id}/close", response_model=ViolationResponse)
@router.post("/{violation_id}/resolve", response_model=ViolationResponse)
async def close_violation(
    violation_id: DbId,
    payload: ViolationCloseRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("resolve_violations")),
):
    """Close a violation: a named actor, what was done, and optionally what was checked.

    ``/resolve`` is the same operation under its old name, kept because an installed console
    and an existing integration call it. It is not a way around the rule: both paths require
    the action, and both refuse an account the violation no longer belongs to.
    """
    violation = await _get_scoped_violation(violation_id, db, user, for_update=True)
    # Permission first: a caller with no close right on this row gets the same 403 whether the
    # row is open or closed, instead of a 409 that confirms a closure they cannot see.
    if not may_close(
        user.role,
        violation.responsible_role,
        owner_user_id=violation.owner_user_id,
        user_id=user.id,
    ):
        raise HTTPException(status_code=403, detail=_ownership_refusal(violation))
    if violation.resolved_at is not None:
        # A genuine retry - same action, same evidence - gets the stored row: a client that
        # retried after a dropped response must not see an error for an action that succeeded.
        # Different words are a different intent, not a retry: answering 200 would tell a
        # second supervisor their closure was recorded while the first one's stands. Reopening
        # is the explicit way to replace a closure.
        same_action = payload.action == violation.action_taken
        same_evidence = payload.evidence == violation.closure_evidence
        if same_action and same_evidence:
            return _to_response(
                violation,
                await _names_for(db, [violation]),
                viewer_role=user.role,
                viewer_id=user.id,
            )
        differed = [
            name
            for name, same in (("action", same_action), ("evidence", same_evidence))
            if not same
        ]
        raise HTTPException(
            status_code=409,
            detail=(
                "This violation was already closed with a different "
                + " and ".join(differed)
                + "; reopen it before closing it again"
            ),
        )

    before = _lifecycle_state(violation)
    moment = utc_now()
    if violation.acknowledged_at is None:
        # Closing without acknowledging is allowed - the person who fixed it may be the person
        # closing it - and it is written down as one step rather than two.
        violation.acknowledged_at = moment
        violation.acknowledged_by = user.id
    if violation.owner_user_id is None:
        violation.owner_user_id = user.id
    violation.closed_by = user.id
    violation.resolved_at = moment
    violation.action_taken = payload.action
    violation.closure_evidence = payload.evidence
    camera = await db.get(Camera, violation.camera_id)
    await add_audit_event(
        db,
        "violation.closed",
        actor_user_id=user.id,
        target_type="violation",
        target_id=violation.id,
        ip_hash=hash_identifier(get_client_ip(request)),
        site_id=camera.site_id if camera is not None else None,
        details={
            "camera_id": violation.camera_id,
            "reason": payload.reason,
            "before": before,
            "after": _lifecycle_state(violation),
        },
    )
    await db.commit()
    await db.refresh(violation)
    return _to_response(
        violation, await _names_for(db, [violation]), viewer_role=user.role, viewer_id=user.id
    )


@router.post("/{violation_id}/reopen", response_model=ViolationResponse)
async def reopen_violation(
    violation_id: DbId,
    payload: ViolationReopenRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("resolve_violations")),
):
    """Return a closed violation to the open queue, keeping the closure it lifted.

    Only an account that could close it may reopen it: reopening is the same authority in the
    other direction. The closure record is copied into ``closure_history`` before the live
    closure fields are cleared, so the row can be closed again without erasing who closed it
    the first time, when, and what they said they did. Each entry also carries the reopen that
    started that cycle, so a second cycle cannot overwrite the first reopen's reason on the row
    without leaving it in the history.
    """
    violation = await _get_scoped_violation(violation_id, db, user, for_update=True)
    if violation.resolved_at is None:
        raise HTTPException(status_code=409, detail="This violation is not closed")
    if not may_close(
        user.role,
        violation.responsible_role,
        owner_user_id=violation.owner_user_id,
        user_id=user.id,
    ):
        raise HTTPException(status_code=403, detail=_ownership_refusal(violation))

    before = _lifecycle_state(violation)
    history = list(violation.closure_history or [])
    history.append(
        {
            "resolved_at": _iso(violation.resolved_at),
            "closed_by": violation.closed_by,
            "action_taken": violation.action_taken,
            "closure_evidence": violation.closure_evidence,
            # The reopen that started this cycle, before the new one overwrites the row.
            "reopened_at": _iso(violation.reopened_at),
            "reopened_by": violation.reopened_by,
            "reopen_reason": violation.reopen_reason,
        }
    )
    violation.closure_history = history
    violation.reopened_at = utc_now()
    violation.reopened_by = user.id
    violation.reopen_reason = payload.reason
    violation.resolved_at = None
    violation.closed_by = None
    violation.action_taken = None
    violation.closure_evidence = None
    # Back in the queue, unclaimed: the acknowledgement belonged to the closure cycle that was
    # just lifted, and a reopened row that still says "acknowledged" is invisible to the open
    # queue while nobody is working it.
    violation.acknowledged_at = None
    violation.acknowledged_by = None
    violation.owner_user_id = None
    camera = await db.get(Camera, violation.camera_id)
    await add_audit_event(
        db,
        "violation.reopened",
        actor_user_id=user.id,
        target_type="violation",
        target_id=violation.id,
        ip_hash=hash_identifier(get_client_ip(request)),
        site_id=camera.site_id if camera is not None else None,
        details={
            "camera_id": violation.camera_id,
            "reason": payload.reason,
            "before": before,
            "after": _lifecycle_state(violation),
        },
    )
    await db.commit()
    await db.refresh(violation)
    return _to_response(
        violation, await _names_for(db, [violation]), viewer_role=user.role, viewer_id=user.id
    )


@router.post("/{violation_id}/reopen", response_model=ViolationResponse)
async def reopen_violation(
    violation_id: int,
    payload: ViolationReopenRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("resolve_violations")),
):
    """Return a closed violation to the open queue, keeping the closure it lifted.

    Only an account that could close it may reopen it: reopening is the same authority in the
    other direction. The closure record is copied into ``closure_history`` before the live
    closure fields are cleared, so the row can be closed again without erasing who closed it
    the first time, when, and what they said they did. Each entry also carries the reopen that
    started that cycle, so a second cycle cannot overwrite the first reopen's reason on the row
    without leaving it in the history.
    """
    violation = await _get_scoped_violation(violation_id, db, user, for_update=True)
    if violation.resolved_at is None:
        raise HTTPException(status_code=409, detail="This violation is not closed")
    if not may_close(
        user.role,
        violation.responsible_role,
        owner_user_id=violation.owner_user_id,
        user_id=user.id,
    ):
        raise HTTPException(status_code=403, detail=_ownership_refusal(violation))

    before = _lifecycle_state(violation)
    history = list(violation.closure_history or [])
    history.append(
        {
            "resolved_at": _iso(violation.resolved_at),
            "closed_by": violation.closed_by,
            "action_taken": violation.action_taken,
            "closure_evidence": violation.closure_evidence,
            # The reopen that started this cycle, before the new one overwrites the row.
            "reopened_at": _iso(violation.reopened_at),
            "reopened_by": violation.reopened_by,
            "reopen_reason": violation.reopen_reason,
        }
    )
    violation.closure_history = history
    violation.reopened_at = utc_now()
    violation.reopened_by = user.id
    violation.reopen_reason = payload.reason
    violation.resolved_at = None
    violation.closed_by = None
    violation.action_taken = None
    violation.closure_evidence = None
    # Back in the queue, unclaimed: the acknowledgement belonged to the closure cycle that was
    # just lifted, and a reopened row that still says "acknowledged" is invisible to the open
    # queue while nobody is working it.
    violation.acknowledged_at = None
    violation.acknowledged_by = None
    violation.owner_user_id = None
    await add_audit_event(
        db,
        "violation.reopened",
        actor_user_id=user.id,
        target_type="violation",
        target_id=violation.id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={
            "camera_id": violation.camera_id,
            "reason": payload.reason,
            "before": before,
            "after": _lifecycle_state(violation),
        },
    )
    await db.commit()
    await db.refresh(violation)
    return _to_response(
        violation, await _names_for(db, [violation]), viewer_role=user.role, viewer_id=user.id
    )
