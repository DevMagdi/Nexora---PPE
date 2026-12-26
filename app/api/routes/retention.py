"""How long the record is kept, and who may shorten it.

The installation keeps evidence for three years and seals it for seven. Reading the setting is
ordinary; shortening it destroys a client's ability to answer a question about an accident, so
it takes two people: one asks, another approves, and the change is written down with both.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbId, in_site_scope
from app.core.auth import require_capability
from app.db.audit import add_audit_event
from app.db.models import ApprovalRequest, RetentionSetting, User, utc_now
from app.db.session import get_db

router = APIRouter(prefix="/retention", tags=["retention"])

SHORTEN_ACTION = "retention.delete_or_shorten"
DEFAULT_EVIDENCE_DAYS = 1095
DEFAULT_LOCKED_DAYS = 2555


class RetentionBody(BaseModel):
    evidence_days: int = Field(ge=1, le=3650)
    violations_days: int = Field(ge=1, le=3650)
    evidence_locked_days: int = Field(ge=1, le=3650)
    approval_id: int | None = None


class ApprovalBody(BaseModel):
    evidence_days: int = Field(ge=1, le=3650)
    violations_days: int = Field(ge=1, le=3650)
    evidence_locked_days: int = Field(ge=1, le=3650)
    reason: str = Field(min_length=8, max_length=500)


def _approved_values(approval: ApprovalRequest) -> dict:
    """The retention the approver actually saw, or an empty dict when the row cannot say."""
    try:
        stored = json.loads(approval.payload or "{}")
    except ValueError:
        return {}
    if not isinstance(stored, dict):
        return {}
    return {
        "evidence_days": stored.get("evidence_days"),
        "violations_days": stored.get("violations_days"),
        "evidence_locked_days": stored.get("evidence_locked_days"),
    }


def _as_response(row: RetentionSetting | None, site_id: int | None) -> dict:
    return {
        "site_id": site_id,
        "evidence_days": row.evidence_days if row else DEFAULT_EVIDENCE_DAYS,
        "violations_days": row.violations_days if row else DEFAULT_EVIDENCE_DAYS,
        "evidence_locked_days": row.evidence_locked_days if row else DEFAULT_LOCKED_DAYS,
        "source": "site" if row and row.site_id is not None else "installation default",
    }


async def _effective(db: AsyncSession, site_id: int | None) -> RetentionSetting | None:
    if site_id is not None:
        row = (
            await db.execute(select(RetentionSetting).where(RetentionSetting.site_id == site_id))
        ).scalar_one_or_none()
        if row is not None:
            return row
    return (
        await db.execute(select(RetentionSetting).where(RetentionSetting.site_id.is_(None)))
    ).scalar_one_or_none()


@router.get("")
async def read_retention(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_retention")),
):
    row = await _effective(db, user.site_id)
    return _as_response(row, user.site_id)


@router.put("")
async def write_retention(
    body: RetentionBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_retention")),
):
    current = await _effective(db, user.site_id)
    current_evidence = current.evidence_days if current else DEFAULT_EVIDENCE_DAYS
    current_violations = current.violations_days if current else DEFAULT_EVIDENCE_DAYS
    current_locked = current.evidence_locked_days if current else DEFAULT_LOCKED_DAYS
    shortens = (
        body.evidence_days < current_evidence
        or body.violations_days < current_violations
        or body.evidence_locked_days < current_locked
    )

    if shortens:
        approval = await db.get(ApprovalRequest, body.approval_id) if body.approval_id else None
        now = utc_now()
        if (
            approval is None
            or approval.action != SHORTEN_ACTION
            or approval.status != "approved"
            or approval.decided_by is None
            or approval.decided_by == user.id
            or (approval.expires_at is not None and approval.expires_at <= now)
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Shortening retention needs a second person: request the change, have "
                    "another account approve it, then apply it with that approval id"
                ),
            )
        # The approver signed a set of numbers, not an intention. Without this the requester
        # could have the change approved at thirty days and then apply one day with the same
        # approval id, which is the whole control defeated.
        approved_values = _approved_values(approval)
        requested_values = {
            "evidence_days": body.evidence_days,
            "violations_days": body.violations_days,
            "evidence_locked_days": body.evidence_locked_days,
        }
        if approved_values != requested_values:
            raise HTTPException(
                status_code=409,
                detail=(
                    "This approval was given for different retention values; request the change "
                    "again with the numbers that were approved"
                ),
            )
        if not in_site_scope(user, approval.site_id):
            # One site's approval never shortens another site's record.
            raise HTTPException(status_code=404, detail="Approval request not found")

    approved_by: int | None = None
    approved_at = None
    approval_id: int | None = None
    if shortens and approval is not None:
        # The sweep acts only on a setting that carries this, so it is written in the same
        # transaction as the change itself.
        approved_by = approval.decided_by
        approved_at = approval.decided_at or utc_now()
        approval_id = approval.id

    row = current if current is not None and current.site_id == user.site_id else None
    if row is None:
        row = RetentionSetting(
            site_id=user.site_id,
            evidence_days=body.evidence_days,
            violations_days=body.violations_days,
            evidence_locked_days=body.evidence_locked_days,
            updated_by=user.id,
            approval_id=approval_id,
            approved_by=approved_by,
            approved_at=approved_at,
        )
        db.add(row)
    else:
        row.evidence_days = body.evidence_days
        row.violations_days = body.violations_days
        row.evidence_locked_days = body.evidence_locked_days
        row.updated_by = user.id
        row.updated_at = utc_now()
        if shortens:
            row.approval_id = approval_id
            row.approved_by = approved_by
            row.approved_at = approved_at
    await add_audit_event(
        db,
        "retention.changed",
        actor_user_id=user.id,
        target_type="retention",
        target_id=str(row.site_id),
        details={
            "evidence_days": body.evidence_days,
            "violations_days": body.violations_days,
            "evidence_locked_days": body.evidence_locked_days,
            "shortened": shortens,
            "approval_id": body.approval_id,
        },
    )
    await db.commit()
    return _as_response(row, row.site_id)


@router.post("/approvals", status_code=201)
async def request_shortening(
    body: ApprovalBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_retention")),
):
    approval = ApprovalRequest(
        action=SHORTEN_ACTION,
        target_type="retention",
        target_id=str(user.site_id),
        site_id=user.site_id,
        payload=json.dumps(
            {
                "evidence_days": body.evidence_days,
                "violations_days": body.violations_days,
                "evidence_locked_days": body.evidence_locked_days,
            }
        ),
        reason=body.reason,
        status="pending",
        requested_by=user.id,
        requested_at=utc_now(),
    )
    db.add(approval)
    await db.flush()
    await add_audit_event(
        db,
        "retention.change_requested",
        actor_user_id=user.id,
        target_type="retention",
        target_id=str(user.site_id),
        details={"approval_id": approval.id, "reason": body.reason},
    )
    await db.commit()
    return {"approval_id": approval.id, "status": approval.status}


@router.post("/approvals/{approval_id}/approve")
async def approve_shortening(
    approval_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("approve_dual_control")),
):
    approval = await db.get(ApprovalRequest, approval_id)
    if approval is None or approval.action != SHORTEN_ACTION:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if approval.status != "pending":
        raise HTTPException(status_code=409, detail="This request has already been decided")
    if approval.requested_by == user.id:
        raise HTTPException(
            status_code=403, detail="The person who asked for it cannot also approve it"
        )
    if approval.site_id is not None and not in_site_scope(user, approval.site_id):
        # A site administrator approves its own site's requests, not the plant next door.
        raise HTTPException(status_code=404, detail="Approval request not found")
    if approval.expires_at is not None and approval.expires_at <= utc_now():
        raise HTTPException(status_code=409, detail="This request has expired; ask again")
    approval.status = "approved"
    approval.decided_by = user.id
    approval.decided_at = utc_now()
    await add_audit_event(
        db,
        "retention.change_approved",
        actor_user_id=user.id,
        target_type="retention",
        target_id=str(approval.site_id),
        details={"approval_id": approval.id},
    )
    await db.commit()
    return {"approval_id": approval.id, "status": approval.status}
