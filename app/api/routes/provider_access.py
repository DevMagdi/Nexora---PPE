"""Our own access to a client's video, which is closed until the client opens it.

A vendor console that can watch any camera at any time is the largest trust problem in this
kind of product. So the default is no access at all: an installation administrator grants it
for a bounded number of hours, with a reason, and every open of a session is written to the
audit trail - granted, refused, and used. A grant that has run out is a new request, not a
renewal.
"""

from __future__ import annotations

import json
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbId
from app.core.auth import get_current_user, require_capability
from app.db.audit import add_audit_event
from app.db.models import ApprovalRequest, User, utc_now
from app.db.session import get_db

router = APIRouter(prefix="/provider-access", tags=["provider access"])

GRANT_ACTION = "provider_access.grant"
MAX_GRANT_HOURS = 8


class GrantRequest(BaseModel):
    reason: str = Field(min_length=8, max_length=500)
    hours: int = Field(default=4, ge=1, le=MAX_GRANT_HOURS)


class GrantResponse(BaseModel):
    id: int
    reason: str
    expires_at: str
    active: bool


def _active(grant: ApprovalRequest, now) -> bool:
    return grant.status == "approved" and grant.expires_at is not None and grant.expires_at > now


@router.post("/grants", response_model=GrantResponse, status_code=201)
async def create_grant(
    body: GrantRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("grant_provider_access")),
):
    """The client opens the door, for a stated reason, for a stated number of hours."""
    now = utc_now()
    grant = ApprovalRequest(
        action=GRANT_ACTION,
        target_type="installation",
        target_id="video",
        site_id=user.site_id,
        payload=json.dumps({"reason": body.reason}),
        reason=body.reason,
        status="approved",
        requested_by=user.id,
        requested_at=now,
        decided_by=user.id,
        decided_at=now,
        expires_at=now + timedelta(hours=body.hours),
    )
    db.add(grant)
    await db.flush()
    await add_audit_event(
        db,
        "provider_access.granted",
        actor_user_id=user.id,
        target_type="installation",
        target_id="video",
        details={"grant_id": grant.id, "hours": body.hours, "reason": body.reason},
    )
    await db.commit()
    await db.refresh(grant)
    return GrantResponse(
        id=grant.id, reason=body.reason, expires_at=grant.expires_at.isoformat(), active=True
    )


@router.get("/grants", response_model=list[GrantResponse])
async def list_grants(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("grant_provider_access")),
):
    rows = (
        (
            await db.execute(
                select(ApprovalRequest)
                .where(ApprovalRequest.action == GRANT_ACTION)
                .order_by(ApprovalRequest.requested_at.desc())
            )
        )
        .scalars()
        .all()
    )
    now = utc_now()
    return [
        GrantResponse(
            id=row.id,
            reason=row.reason or "",
            expires_at=row.expires_at.isoformat() if row.expires_at else "",
            active=_active(row, now),
        )
        for row in rows
    ]


@router.delete("/grants/{grant_id}", status_code=204)
async def revoke_grant(
    grant_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("grant_provider_access")),
):
    grant = await db.get(ApprovalRequest, grant_id)
    if grant is None or grant.action != GRANT_ACTION:
        raise HTTPException(status_code=404, detail="Grant not found")
    if grant.status != "expired":
        grant.status = "expired"
        grant.decided_at = utc_now()
        await add_audit_event(
            db,
            "provider_access.revoked",
            actor_user_id=user.id,
            target_type="installation",
            target_id="video",
            details={"grant_id": grant.id},
        )
        await db.commit()


@router.post("/sessions")
async def open_session(
    request: Request,
    grant_id: int = Query(..., ge=1, le=2_147_483_647),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Open a provider session against a live grant - and write down that it happened.

    A refusal is recorded too: "we were told no" is the row a client wants to find when they
    ask who tried to look.
    """
    grant = await db.get(ApprovalRequest, grant_id)
    now = utc_now()
    if grant is None or grant.action != GRANT_ACTION or not _active(grant, now):
        await add_audit_event(
            db,
            "provider_access.denied",
            actor_user_id=user.id,
            target_type="installation",
            target_id="video",
            details={"grant_id": grant_id, "reason": "no active grant"},
        )
        await db.commit()
        raise HTTPException(
            status_code=403,
            detail="Video access for the provider is closed; the client has to grant it",
        )
    await add_audit_event(
        db,
        "provider_access.session_opened",
        actor_user_id=user.id,
        target_type="installation",
        target_id="video",
        details={"grant_id": grant.id, "expires_at": grant.expires_at.isoformat()},
    )
    await db.commit()
    return {"grant_id": grant.id, "expires_at": grant.expires_at.isoformat(), "active": True}
