"""Camera health on screen and in the feed.

The point of these endpoints is that a supervisor never has to wonder whether the calm
screen means "nothing happened" or "the camera has been dead since 3 a.m.".
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbId, apply_site_scope, get_camera_manager, require_visible_camera
from app.camera.manager import CameraManager
from app.core.auth import get_current_user, require_capability
from app.core.rate_limit import get_client_ip
from app.db.audit import add_audit_event, hash_identifier
from app.db.models import Camera, CameraHealthEvent, User
from app.db.session import get_db

router = APIRouter(tags=["camera health"])


def _event_payload(event: CameraHealthEvent, camera_name: str | None) -> dict:
    return {
        "id": event.id,
        "camera_id": event.camera_id,
        "camera_name": camera_name,
        "kind": event.kind,
        "severity": event.severity,
        "message": event.message,
        "details": event.details,
        "created_at": event.created_at.isoformat() if event.created_at else None,
        "acknowledged_at": (event.acknowledged_at.isoformat() if event.acknowledged_at else None),
    }


@router.get("/camera-health/events")
async def list_health_events(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    camera_id: int | None = Query(default=None, gt=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = select(CameraHealthEvent, Camera.name).join(
        Camera, Camera.id == CameraHealthEvent.camera_id
    )
    query = apply_site_scope(query, user)
    if camera_id is not None:
        query = query.where(CameraHealthEvent.camera_id == camera_id)
    query = query.order_by(CameraHealthEvent.created_at.desc()).limit(limit)
    rows = (await db.execute(query)).all()
    return {"events": [_event_payload(event, name) for event, name in rows]}


@router.get("/cameras/{camera_id}/health")
async def camera_health(
    camera_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    camera = await db.get(Camera, camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found")
    require_visible_camera(camera, user)
    manager: CameraManager = get_camera_manager(request)
    live = manager.camera_health(camera_id)
    recent = (
        (
            await db.execute(
                select(CameraHealthEvent)
                .where(CameraHealthEvent.camera_id == camera_id)
                .order_by(CameraHealthEvent.created_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    return {
        "camera_id": camera_id,
        "camera_name": camera.name,
        "state": (live or {}).get("state", "off"),
        "reasons": (live or {}).get("reasons", []),
        "frame_age_seconds": (live or {}).get("frame_age_seconds"),
        "last_frame_at": (live or {}).get("last_frame_at"),
        "resolution": (live or {}).get("resolution"),
        "view_changed": bool((live or {}).get("view_changed")) or camera.zones_stale_at is not None,
        "zones_stale": camera.zones_stale_at is not None,
        "clock_drift_seconds": (live or {}).get("clock_drift_seconds"),
        "connection_status": manager.get_connection_status(camera_id),
        "last_error": manager.get_last_error(camera_id) or camera.last_error,
        "events": [_event_payload(event, camera.name) for event in recent],
    }


@router.post("/cameras/{camera_id}/view/confirm")
async def confirm_view(
    camera_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_cameras")),
):
    """A person looked at the current picture: the zones still describe the area."""
    camera = await db.get(Camera, camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found")
    require_visible_camera(camera, user)
    manager: CameraManager = get_camera_manager(request)
    confirmed = await manager.confirm_view(camera_id)
    if not confirmed:
        # No live frame to confirm against: say so instead of clearing the flag blind.
        raise HTTPException(
            status_code=409,
            detail="لا يوجد إطار حالي من هذه الكاميرا لتأكيد الزوايا عليه؛ شغّل الكاميرا أولًا.",
        )
    camera.zones_stale_at = None
    await add_audit_event(
        db,
        "camera.view_confirmed",
        actor_user_id=user.id,
        target_type="camera",
        target_id=camera_id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"site_id": camera.site_id},
    )
    await db.commit()
    return {"camera_id": camera_id, "zones_stale": False}


@router.post("/camera-health/events/{event_id}/acknowledge")
async def acknowledge_event(
    event_id: DbId,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("resolve_violations")),
):
    event = await db.get(CameraHealthEvent, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Health event not found")
    camera = await db.get(Camera, event.camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Health event not found")
    require_visible_camera(camera, user)
    event.acknowledged_at = datetime.now(UTC).replace(tzinfo=None)
    await db.commit()
    return {"id": event_id, "acknowledged_at": event.acknowledged_at.isoformat()}
