from __future__ import annotations

import asyncio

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

    Liveness (`/health`) stays a plain process check, because a container that fails liveness
    gets restarted. Readiness answers the harder question, and it answers it with a real round
    trip: a `SELECT 1` through the same engine every request uses, bounded by a timeout. A
    cached flag or a URL that parses would both say yes to an instance that cannot serve a
    single request, which is how a broken deploy reports healthy and a load balancer keeps
    sending it traffic.

    The answer names the dependency that is down. A probe that reads one word cannot tell a
    dead database from a dead process, and the two call for different responses; "the database
    is down" is not a secret a caller who can already see 503s does not have.
    """
    database_ok = await _database_answers()
    manager: CameraManager | None = getattr(request.app.state, "camera_manager", None)
    cameras = manager.health_snapshot() if manager is not None else None

    if not database_ok:
        return JSONResponse(status_code=503, content={"status": "unavailable", "database": "down"})
    if cameras is None:
        # The database is fine but this process never built its camera manager: it can serve
        # history and evidence but nothing live, and it says so instead of claiming ready.
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "database": "ok", "cameras": "unavailable"},
        )
    camera_list = cameras.get("camera_list", "ok")
    if camera_list != "ok":
        # The database answers and the process is up, but its camera list has never been read:
        # it is monitoring nothing, and a probe that called that ready would be the same lie as
        # an empty plant. Both unread states count - `unavailable` after a failed read and
        # `not_attempted` before the first one - because either way nothing was read, and a
        # readiness answer that trusts the lifespan to have called start() is one refactor away
        # from claiming ready over a manager watching nothing. The manager reads the list again
        # on its own interval, so `unavailable` clears by itself once the database answers.
        return JSONResponse(
            status_code=503,
            content={
                "status": "unavailable",
                "database": "ok",
                "cameras": "unavailable",
                "camera_list": camera_list,
            },
        )
    return {"status": "ok", "database": "ok", "cameras": camera_list}


async def _database_answers(timeout_seconds: float = 2.0) -> bool:
    """One real query through the pool, bounded so a probe fails fast.

    The timeout is the point: a readiness probe that hangs is indistinguishable from one that
    never answered, and the instance stays in rotation for as long as the wait lasts.
    """
    from sqlalchemy import text

    from app.db.session import AsyncSessionLocal

    try:
        async with asyncio.timeout(timeout_seconds):
            async with AsyncSessionLocal() as session:
                await session.execute(text("SELECT 1"))
    except Exception:
        return False
    return True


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
