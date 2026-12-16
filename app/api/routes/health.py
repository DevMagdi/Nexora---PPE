from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.deps import get_camera_manager
from app.camera.manager import CameraManager
from app.core.auth import require_roles
from app.db.models import User

router = APIRouter(tags=["health"])


@router.get("/health")
async def health():
    # Keep this endpoint suitable for a reverse-proxy liveness probe: do not
    # disclose model state, database details, paths, versions, or camera counts.
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request):
    """Readiness for a deployment probe: can this process actually serve requests?

    Liveness (`/health`) stays a plain process check, because a container that fails
    liveness gets restarted. Readiness answers the harder question: is the database
    reachable and are the camera workers alive? A camera that is down at a client site
    is reported as degraded rather than taking the whole service out of rotation,
    since the API, history and evidence frames are still served.
    """
    from sqlalchemy import text

    from app.db.session import AsyncSessionLocal

    database_ok = True
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        database_ok = False

    manager: CameraManager | None = getattr(request.app.state, "camera_manager", None)
    cameras = manager.health_snapshot() if manager is not None else None

    body = {
        "status": "ok" if database_ok and cameras is not None else "unavailable",
        "database": "ok" if database_ok else "unavailable",
        "camera_manager": "ok" if cameras is not None else "unavailable",
        "cameras": cameras,
    }
    if not database_ok or cameras is None:
        return JSONResponse(status_code=503, content=body)
    return body


@router.get("/metrics")
async def metrics(
    request: Request,
    user: User = Depends(require_roles("admin")),
):
    manager: CameraManager = get_camera_manager(request)
    return {
        "cameras_active": manager.active_count(),
        "cameras": manager.counts_snapshot(),
    }
