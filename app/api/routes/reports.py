"""Shift report endpoints.

One endpoint, because a report is one thing: the violations of a shift, the cameras that were
supposed to be watching, and what the system recorded about the ones that were not.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user, require_capability
from app.core.rate_limit import enforce_heavy_limit, get_client_ip
from app.core.roles import requires_zone
from app.db.audit import hash_identifier, record_read_event
from app.db.models import Camera, CameraHealthEvent, CameraZone, Site, User, Violation
from app.db.session import get_db
from app.reports.head_states import head_state_rows, head_state_window
from app.reports.shift import (
    SHIFTS,
    HealthRow,
    ViolationRow,
    build_shift_report,
    current_shift,
    render_shift_report_text,
    shift_window,
)
from app.schemas.report import (
    CountRow,
    CoverageRow,
    HeadStateCounts,
    ReportLine,
    ShiftReportResponse,
)

router = APIRouter(prefix="/reports", tags=["reports"])


async def _scoped_site(site_id: int, db: AsyncSession, user: User) -> Site:
    """The site this account may read, or 404. The rule lives in deps so every route shares it."""
    from app.api.deps import require_scoped_site

    return await require_scoped_site(site_id, db, user)


def _zone_scope(query, user):
    """The zone rule, applied to a report the same way the queue applies it.

    A zone-confined officer holds ``view_reports`` and read the whole plant in the shift report
    while their queue showed three rows - the same defect as the queue, in the one place the
    rule never reached. The rule itself is not re-implemented here: it is ``apply_zone_scope``
    from deps, which is what the list, the queue, the counts and the evidence route call.
    """
    from app.api.deps import apply_zone_scope

    return apply_zone_scope(query, user, Violation.zone)


def _csv_safe(value):
    """A cell a spreadsheet will not run as a formula.

    The camera name is written by an operator and this file leaves the building, so the same
    rule the violation export follows applies here.
    """
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value


@router.get("/shifts", response_model=list[dict])
async def list_shifts(user: User = Depends(get_current_user)):
    """The shift definitions, so a screen never invents its own idea of a shift.

    ``is_current`` is answered by the site's clock, so a report screen can open on the shift
    the operator is standing in instead of on the morning shift at seven in the evening.
    """
    now_shift = current_shift().key
    return [
        {"key": shift.key, "label": shift.label, "is_current": shift.key == now_shift}
        for shift in SHIFTS.values()
    ]


@router.get("/shift", response_model=ShiftReportResponse)
async def shift_report(
    request: Request,
    site_id: int = Query(..., ge=1, le=2_147_483_647),
    day: date = Query(...),
    shift: str = Query("morning"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("view_reports")),
):
    await enforce_heavy_limit("reports.shift", user.id, limit=30)
    if shift not in SHIFTS:
        raise HTTPException(
            status_code=422, detail=f"Unknown shift; expected one of {sorted(SHIFTS)}"
        )
    site = await _scoped_site(site_id, db, user)

    start, end = shift_window(shift, day)
    start_utc = start.astimezone(UTC).replace(tzinfo=None)
    end_utc = end.astimezone(UTC).replace(tzinfo=None)

    camera_query = select(Camera.id, Camera.name).where(Camera.site_id == site.id)
    if requires_zone(user.role):
        # The cameras this account's zone actually covers, from the zones drawn on them. A
        # report that names every camera at the plant is the same leak in a different column.
        zone = (user.zone or "").strip()
        camera_query = camera_query.join(CameraZone, CameraZone.camera_id == Camera.id).where(
            CameraZone.name == zone
        )
    cameras = (await db.execute(camera_query)).all()
    camera_names = {row[0]: row[1] for row in cameras}

    row_query = (
        select(Violation)
        .join(Camera, Camera.id == Violation.camera_id)
        .where(
            Camera.site_id == site.id,
            Violation.timestamp >= start_utc,
            Violation.timestamp < end_utc,
        )
    )
    rows = (
        (await db.execute(_zone_scope(row_query, user).order_by(Violation.timestamp)))
        .scalars()
        .all()
    )

    health_rows = (
        await db.execute(
            select(CameraHealthEvent, Camera.name)
            .join(Camera, Camera.id == CameraHealthEvent.camera_id)
            .where(
                Camera.site_id == site.id,
                CameraHealthEvent.created_at >= start_utc,
                CameraHealthEvent.created_at < end_utc,
            )
            .order_by(CameraHealthEvent.created_at)
        )
    ).all()

    # The shift's head states, from the samples the cameras wrote. An uncertain head is
    # neither a violation nor a clean record, so it is handed to the report as its own count.
    head_summary = await head_state_window(db, list(camera_names), start_utc, end_utc)
    report = build_shift_report(
        site_name=site.name,
        day=day,
        shift_key=shift,
        violations=[
            ViolationRow(
                id=row.id,
                occurred_at=row.timestamp,
                camera_name=camera_names.get(row.camera_id, f"كاميرا {row.camera_id}"),
                zone=row.zone,
                rule=row.violation_type,
                confidence=row.confidence,
                has_evidence=bool(row.frame_path),
            )
            for row in rows
        ],
        camera_names=[name for name in camera_names.values()],
        health_events=[
            HealthRow(
                camera_name=name,
                kind=event.kind,
                message=event.message,
                occurred_at=event.created_at,
            )
            for event, name in health_rows
        ],
        generated_at=datetime.now(UTC),
        head_states=head_summary.summary,
    )

    # A report is the shift's record leaving the console: who asked for it is recorded with
    # the window it covers.
    await record_read_event(
        "report.shift_generated",
        db,
        actor_user_id=user.id,
        target_type="site",
        target_id=site_id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"day": day.isoformat(), "shift": shift},
    )

    return ShiftReportResponse(
        site=report.site,
        site_id=site.id,
        shift=report.shift,
        shift_key=shift,
        day=report.day.isoformat(),
        day_label=report.day_label,
        window=report.window,
        generated_at=report.generated_at,
        total=report.total,
        lines=[
            ReportLine(
                time=line.time,
                camera=line.camera,
                zone=line.zone,
                rule=line.rule,
                confidence=line.confidence,
                evidence=line.evidence,
            )
            for line in report.lines
        ],
        by_rule=[CountRow(label=label, count=count) for label, count in report.by_rule],
        by_zone=[CountRow(label=label, count=count) for label, count in report.by_zone],
        coverage=[
            CoverageRow(camera=row.camera, violations=row.violations, notes=list(row.notes))
            for row in report.coverage
        ],
        notes=list(report.notes),
        head_states=HeadStateCounts(**head_summary.as_dict()),
        text=render_shift_report_text(report),
    )


@router.get("/head-states/export")
async def export_head_states(
    request: Request,
    site_id: int = Query(..., ge=1, le=2_147_483_647),
    day: date = Query(...),
    shift: str = Query("morning"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("export_data")),
):
    """The shift's head states as a file a supervisor can open in a spreadsheet.

    One row per camera per hour, and the three counts never merged. The share column is the
    helmets over the heads that could be judged, so an hour that produced five uncertain heads
    and no verdict has no share at all instead of a reassuring 100%. That is the whole point of
    the file: a reader cannot mistake an unreadable head for a compliant one.
    """
    await enforce_heavy_limit("reports.head_states_export", user.id, limit=20)
    if shift not in SHIFTS:
        raise HTTPException(
            status_code=422, detail=f"Unknown shift; expected one of {sorted(SHIFTS)}"
        )
    site = await _scoped_site(site_id, db, user)
    start, end = shift_window(shift, day)
    start_utc = start.astimezone(UTC).replace(tzinfo=None)
    end_utc = end.astimezone(UTC).replace(tzinfo=None)
    # The same zone rule as the shift report: an export is the report leaving the building, and
    # it covered every camera at the plant for an account confined to one zone.
    camera_query = select(Camera.id, Camera.name).where(Camera.site_id == site.id)
    if requires_zone(user.role):
        zone = (user.zone or "").strip()
        camera_query = camera_query.join(CameraZone, CameraZone.camera_id == Camera.id).where(
            CameraZone.name == zone
        )
    cameras = (await db.execute(camera_query)).all()
    names = {row[0]: row[1] for row in cameras}
    rows = await head_state_rows(db, list(names), start_utc, end_utc)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "camera_id",
            "camera",
            "hour_utc",
            "helmet",
            "no_helmet",
            "uncertain",
            "counted_heads",
            "helmet_share_excluding_uncertain",
            "note",
        ]
    )
    for camera_id, bucket, helmet, no_helmet, uncertain in rows:
        counted_heads = int(helmet or 0) + int(no_helmet or 0)
        share = f"{int(helmet or 0) / counted_heads:.3f}" if counted_heads else ""
        note = ""
        if uncertain:
            note = "uncertain heads are not compliance evidence and are outside the share"
        writer.writerow(
            [
                camera_id,
                _csv_safe(names.get(camera_id, "")),
                bucket.isoformat(sep=" "),
                int(helmet or 0),
                int(no_helmet or 0),
                int(uncertain or 0),
                counted_heads,
                share,
                note,
            ]
        )

    await record_read_event(
        "report.head_states_exported",
        db,
        actor_user_id=user.id,
        target_type="site",
        target_id=site.id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"day": day.isoformat(), "shift": shift, "rows": len(rows)},
    )

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename=head-states.csv",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
