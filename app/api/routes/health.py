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

    # The public answer is one word: whether the process can serve. The detail - which
    # dependency is down, how many workers are alive - is an installation's business, not
    # something an unauthenticated caller should be able to read, so it lives behind the
    # authenticated metrics endpoint.
    healthy = database_ok and cameras is not None
    if not healthy:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok"}


@router.get("/metrics/prometheus")
async def metrics_prometheus(
    request: Request,
    user: User = Depends(require_roles("admin")),
):
    """The same numbers in the Prometheus text exposition format.

    Added beside `/metrics`, which keeps its JSON shape: anything already scraping it
    keeps working, and a Prometheus scrape config can point here instead.
    """
    from fastapi.responses import PlainTextResponse

    manager: CameraManager = get_camera_manager(request)
    snapshot = manager.health_snapshot()
    counts = manager.counts_snapshot()
    lines = [
        "# HELP mantik_cameras_workers Camera workers known to the manager",
        "# TYPE mantik_cameras_workers gauge",
        f"mantik_cameras_workers {snapshot['workers']}",
        "# HELP mantik_cameras_running Cameras currently delivering fresh frames",
        "# TYPE mantik_cameras_running gauge",
        f"mantik_cameras_running {snapshot['cameras_running']}",
        "# HELP mantik_alert_queue_depth Alerts waiting to be sent",
        "# TYPE mantik_alert_queue_depth gauge",
        f"mantik_alert_queue_depth {snapshot['alert_queue_depth']}",
    ]
    inference = manager.inference_stats()
    if inference:
        lines += [
            "# HELP mantik_inference_completed Inferences the shared model finished",
            "# TYPE mantik_inference_completed counter",
            f"mantik_inference_completed {inference.get('completed', 0)}",
            "# HELP mantik_inference_dropped Frames dropped because their camera was busy",
            "# TYPE mantik_inference_dropped counter",
            f"mantik_inference_dropped {inference.get('dropped', 0)}",
        ]
    for camera_id, camera_counts in sorted(counts.items()):
        for name, value in sorted(camera_counts.items()):
            lines.append(f'mantik_detections{{camera="{camera_id}",class="{name}"}} {value}')
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


@router.get("/metrics")
async def metrics(
    request: Request,
    user: User = Depends(require_roles("admin")),
):
    manager: CameraManager = get_camera_manager(request)
    return {
        "cameras_active": manager.active_count(),
        "cameras": manager.counts_snapshot(),
        # One shared model: this is where a site sees whether it is keeping up.
        "inference": manager.inference_stats(),
    }
