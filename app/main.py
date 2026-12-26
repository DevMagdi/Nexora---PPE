from __future__ import annotations

import asyncio
import contextlib
import os
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy.exc as sqlalchemy_errors
from alembic import command
from alembic.config import Config
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.alerts.channels import assert_delivery_configured, delivery_state
from app.api.deps import in_site_scope, require_scoped_site
from app.core import csrf
from app.core.auth import ensure_jwt_secret_strength, get_current_user_media
from app.core.config import settings
from app.core.logging import configure_root_logger, get_logger
from app.core.roles import requires_portfolio, requires_zone
from app.db.availability import (
    RETRY_AFTER_SECONDS,
    SATURATED_DETAIL,
    SATURATED_RETRY_AFTER_SECONDS,
    UNAVAILABLE_DETAIL,
    database_cannot_read,
    database_saturated,
    database_unreachable,
    unavailable_detail,
    unreadable_reason,
    unreadable_resource,
)
from app.db.driver_hints import database_backend_label, database_startup_hint
from app.db.models import Camera, User, Violation
from app.db.secret_box import ensure_secret_encryption_key
from app.db.session import assert_production_database, get_db, init_db

logger = get_logger(__name__)

_FRAME_PATH_RE = re.compile(r"^camera_(\d+)/[A-Za-z0-9_.-]+\.jpg$")
FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


def _upgrade_database_sync() -> None:
    """Apply versioned schema changes before serving requests."""
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    try:
        command.upgrade(config, "head")
    except Exception as exc:
        # Surface missing DB drivers / bad URLs as an actionable message instead
        # of a raw SQLAlchemy traceback (e.g. MSSQL without aioodbc/pyodbc).
        hint_url = settings.MIGRATION_DATABASE_URL or settings.DATABASE_URL
        raise RuntimeError(database_startup_hint(hint_url, exc)) from exc


async def upgrade_database() -> None:
    await asyncio.to_thread(_upgrade_database_sync)


async def _database_startup(step_name: str, step) -> None:  # noqa: ANN001
    """Run one database startup step, tolerating a database that is not up yet.

    A client install starts the API and the database together, and a managed
    instance can refuse the first connections. Waiting a few seconds turns that
    race into a normal start instead of a dead container that needs a human.
    """
    attempts = settings.DB_STARTUP_RETRY_ATTEMPTS
    delay = settings.DB_STARTUP_RETRY_DELAY_SECONDS
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            await step()
            if attempt > 1:
                logger.info("%s succeeded on attempt %d/%d", step_name, attempt, attempts)
            return
        except Exception as exc:  # noqa: BLE001 - retried, then re-raised below
            last = exc
            if attempt >= attempts:
                break
            logger.warning(
                "%s failed (attempt %d/%d, %s); retrying in %.1fs",
                step_name,
                attempt,
                attempts,
                type(exc).__name__,
                delay,
            )
            if delay > 0:
                await asyncio.sleep(delay)
    logger.error("%s failed after %d attempt(s)", step_name, attempts)
    assert last is not None
    raise last


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    configure_root_logger(settings.LOG_LEVEL)
    logger.info("Starting Mantik PPE API (env=%s)", settings.APP_ENV)
    logger.info("Database backend: %s", database_backend_label(settings.DATABASE_URL))
    # Before anything else touches the database: a production install on a file inside its own
    # container would serve until the container is recreated and then lose the record.
    assert_production_database()
    # Fail fast with a clear message instead of PyJWT's InsecureKeyLengthWarning
    # surfacing later at the first login/media request.
    ensure_jwt_secret_strength()
    # The same rule for the key that protects stored secrets: without it the first sign-in of
    # a new install cannot store the administrator's TOTP seed and dies on the enrolment step.
    ensure_secret_encryption_key()

    # A production installation that cannot alert anybody refuses to start: a plant that installs
    # this and hears nothing assumes the site is safe. In development it is a loud warning.
    delivery = delivery_state()
    if not delivery["can_deliver"]:
        logger.error(delivery["message"])
    assert_delivery_configured()

    if settings.APP_ENV == "dev" and "JWT_SECRET" not in settings.model_fields_set:
        logger.warning(
            "JWT_SECRET is unset; this development key is ephemeral and access/media sessions "
            "will be invalidated after a backend restart. Set JWT_SECRET in .env with "
            "`python scripts/gen_jwt_secret.py` for stable local sessions."
        )

    if settings.APP_ENV == "dev" and "BOOTSTRAP_PASSWORD" not in settings.model_fields_set:
        logger.warning(
            "Development bootstrap credentials (dev only): %s / %s",
            settings.BOOTSTRAP_USERNAME,
            settings.BOOTSTRAP_PASSWORD,
        )

    from app.core.detector import DeferredDetector, PPEDetector, require_model_file

    if settings.PPE_DETECTOR_LAZY:
        # The artifact still has to be there and still has to pass its pin; only the model
        # build moves to the first detection.
        require_model_file(settings.PPE_MODEL_PATH)
        app.state.detector = DeferredDetector()
        logger.warning(
            "PPE_DETECTOR_LAZY is on: the checkpoint at %s loads on the first detection, not "
            "at boot. Detection is not exercised until then.",
            settings.PPE_MODEL_PATH,
        )
        identity = None
    else:
        logger.info("Loading the industrial PPE checkpoint (%s)...", settings.PPE_MODEL_PATH)
        # Fail closed if the artifact is absent, fails the SHA-256 pin, or its class contract
        # is invalid. The identity below is what /api/v1/meta/system reports.
        app.state.detector = await asyncio.to_thread(PPEDetector)
        identity = getattr(app.state.detector, "model_identity", None)
    if isinstance(identity, dict):
        logger.info(
            "Serving checkpoint %s (%s, sha256=%s, pin=%s)",
            identity["path"],
            identity["backend"],
            identity["sha256"],
            "enforced" if identity["pin"]["enforced"] else "not configured",
        )

    os.makedirs(settings.FRAMES_DIR, exist_ok=True)

    # Fail closed: schema updates are versioned and applied before the app starts.
    logger.info("Applying database migrations...")
    try:
        await _database_startup("database migrations", upgrade_database)
    except Exception:
        logger.exception(
            "Database migration failed; API startup is stopping before camera initialization."
        )
        raise
    logger.info("Database migrations applied")
    logger.info("Verifying application database connection and schema...")
    try:
        await _database_startup("database schema verification", init_db)
    except Exception:
        logger.exception(
            "Database schema verification failed after Alembic; API startup is stopping."
        )
        raise
    logger.info("Database schema is up to date")

    from app.db.audit import assert_audit_table_is_append_only
    from app.db.session import AsyncSessionLocal, assert_database_encoding_is_utf8

    async with AsyncSessionLocal() as session:
        await assert_database_encoding_is_utf8(session)
        await assert_audit_table_is_append_only(session)

    from app.db.repository import ensure_bootstrap_user

    logger.info("Ensuring bootstrap admin user...")
    await ensure_bootstrap_user(
        username=settings.BOOTSTRAP_USERNAME,
        password=settings.BOOTSTRAP_PASSWORD,
    )
    logger.info("Bootstrap user check complete")

    if FRONTEND_DIST.is_dir() and (FRONTEND_DIST / "index.html").is_file():
        logger.info("Frontend bundle found — SPA will be served from %s", FRONTEND_DIST)
    else:
        logger.info(
            "Frontend bundle not found — API-only mode "
            "(dev docs at /docs, dashboard via `npm run dev` in frontend/)"
        )

    from app.camera.manager import CameraManager

    logger.info("Starting camera manager...")
    app.state.camera_manager = CameraManager(app.state.detector)
    await app.state.camera_manager.start()
    logger.info("Camera manager started — API is ready")

    # The retention sweep only deletes against an approved setting, so it is safe to start
    # with every installation and inert on a fresh one.
    from app.retention_job import sweep_loop

    app.state.retention_task = asyncio.create_task(sweep_loop(), name="retention-sweep")

    # The overdue sweep sends nothing and deletes nothing: it moves a violation nobody dealt
    # with one role up the site's chain, so a passed due time changes who owns the row instead
    # of only changing its colour on a screen.
    from app.escalation_job import sweep_loop as escalation_loop

    app.state.escalation_task = asyncio.create_task(escalation_loop(), name="violation-escalation")

    yield

    logger.info("Shutting down retention sweep...")
    retention_task = getattr(app.state, "retention_task", None)
    if retention_task is not None:
        retention_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await retention_task

    logger.info("Shutting down the violation escalation sweep...")
    escalation_task = getattr(app.state, "escalation_task", None)
    if escalation_task is not None:
        escalation_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await escalation_task

    logger.info("Shutting down camera manager...")
    await app.state.camera_manager.stop()
    # Release pooled connections and their worker threads so a restarted process
    # does not inherit half-open connections (and SQLite leaves no stray threads).
    from app.db.session import engine

    await engine.dispose()
    logger.info("Shutdown complete")


# One evidence-view row per person and file per minute: enough to answer who looked, not
# enough for a page of thumbnails to become a page of audit rows.
_EVIDENCE_AUDIT_WINDOW = timedelta(minutes=1)
_evidence_audit_seen: dict[tuple[int, str], datetime] = {}


async def _record_evidence_view(db, request: Request, user: User, path: str) -> None:
    from app.core.rate_limit import get_client_ip
    from app.db.audit import hash_identifier, record_read_event

    now = datetime.now(UTC)
    key = (user.id, path)
    last = _evidence_audit_seen.get(key)
    if last is not None and now - last < _EVIDENCE_AUDIT_WINDOW:
        return
    _evidence_audit_seen[key] = now
    if len(_evidence_audit_seen) > 5000:
        _evidence_audit_seen.clear()
    await record_read_event(
        "evidence.viewed",
        db,
        actor_user_id=user.id,
        target_type="frame",
        target_id=path,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"path": request.url.path},
    )


def create_app() -> FastAPI:
    app = FastAPI(
        title="Mantik Industrial PPE API",
        description="Industrial safety monitoring for factories, construction sites, workshops and warehouses",
        version="4.0.0",
        lifespan=lifespan,
        docs_url=None if settings.APP_ENV == "prod" else "/docs",
        redoc_url=None if settings.APP_ENV == "prod" else "/redoc",
        openapi_url=None if settings.APP_ENV == "prod" else "/openapi.json",
    )

    app.state.inference_slots = asyncio.Semaphore(2)
    app.state.login_rate_limiter = None
    from app.core.rate_limit import SlidingWindowRateLimiter

    app.state.login_rate_limiter = SlidingWindowRateLimiter(
        settings.LOGIN_RATE_LIMIT,
        settings.LOGIN_RATE_WINDOW_SECONDS,
    )

    from app.api.upload_limit import UploadLimitMiddleware

    app.add_middleware(UploadLimitMiddleware)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=settings.allowed_hosts,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
        max_age=600,
    )

    async def database_outage_is_not_a_logout(request: Request, exc: Exception) -> JSONResponse:
        """A database that cannot be reached is 503, not 401 and not 500.

        Registered for the classes a database outage arrives as: the operating system's
        connection errors (asyncpg lets them through untouched), SQLAlchemy's wrapped
        database errors, and its pool timeout. Anything that is not the database being
        unreachable is re-raised, so a genuine 500 stays one and a genuinely bad credential
        keeps its own 401 - the credential was never judged when the lookup itself failed.
        """
        if database_saturated(exc):
            # A full pool is not a dead database: the client is told busy, and retries in a
            # second instead of being told the store is gone.
            logger.error("Database pool exhausted during %s %s", request.method, request.url.path)
            return JSONResponse(
                status_code=503,
                content={
                    "detail": SATURATED_DETAIL,
                    "status": "busy",
                    "database": "saturated",
                },
                headers={"Retry-After": str(SATURATED_RETRY_AFTER_SECONDS)},
            )
        if not database_unreachable(exc):
            if database_cannot_read(exc):
                # The database answered and could not serve this read: a table that is not there
                # (42P01) or a role without the privilege (42501). One place answers both, for
                # every endpoint, because the four reads the console opens with had each been
                # left to answer 500 - "the console is broken" - while /ready said the same
                # table was unreadable. 503 names the state, the resource is named when the
                # driver's message names the relation, and Retry-After says it clears on its own
                # once an operator restores the grant or the table.
                resource = unreadable_resource(exc)
                logger.error(
                    "Database could not read %s during %s %s (%s)",
                    resource or "a relation this request needs",
                    request.method,
                    request.url.path,
                    type(exc).__name__,
                )
                body = {
                    "detail": unavailable_detail(request.method),
                    "status": "unavailable",
                    "database": "ok",
                    "reason": unreadable_reason(exc) or "unreadable",
                }
                if resource:
                    body[resource] = "unavailable"
                return JSONResponse(
                    status_code=503,
                    content=body,
                    headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
                )
            raise exc
        logger.error(
            "Database unreachable during %s %s (%s)",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=503,
            content={
                "detail": UNAVAILABLE_DETAIL,
                "status": "unavailable",
                "database": "down",
            },
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        )

    # OSError is the umbrella the operating system's connection failures arrive under: refused,
    # reset, and - for the unix-socket URL a same-host database normally uses - the socket file
    # that a stopped server took with it. The handler classifies before it answers, so a
    # failure that is not the database's is re-raised and stays the 500 it was.
    for error_type in (
        OSError,
        sqlalchemy_errors.DBAPIError,
        sqlalchemy_errors.TimeoutError,
    ):
        app.add_exception_handler(error_type, database_outage_is_not_a_logout)

    @app.middleware("http")
    async def secure_http_responses(request: Request, call_next):
        if (
            settings.APP_ENV == "prod"
            and request.url.scheme != "https"
            and request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
            != "https"
        ):
            return JSONResponse(status_code=400, content={"detail": "HTTPS is required"})

        # Every request that changes something carries the double-submit token, in every
        # environment: a check that only runs in production is a check nobody has tested.
        if csrf.needs_check(request) and not csrf.verify(request):
            return JSONResponse(
                status_code=403,
                content={"detail": "CSRF token missing or invalid"},
            )

        origin = request.headers.get("origin")
        if (
            settings.APP_ENV == "prod"
            and origin
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and origin.rstrip("/") not in settings.cors_origins
        ):
            return JSONResponse(status_code=403, content={"detail": "Untrusted request origin"})

        response = await call_next(request)
        if not request.cookies.get(csrf.CSRF_COOKIE):
            # First response of a session hands the page its token. The page reads it and
            # sends it back in the header on the next write.
            csrf.set_csrf_cookie(response, request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if settings.APP_ENV != "dev":
            response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if settings.APP_ENV != "dev":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; base-uri 'self'; object-src 'none'; "
                "frame-ancestors 'none'; form-action 'self'; "
                "img-src 'self' data: blob:; font-src 'self' data:; "
                "style-src 'self' 'unsafe-inline'; script-src 'self'; "
                "connect-src 'self' ws: wss:"
            )
        if settings.APP_ENV == "prod":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path.startswith(("/api/", "/frames/")):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/assets/"):
            # Vite emits content-hashed filenames, so they are safe to cache
            # forever; index.html (below) must never be cached or browsers
            # keep booting a stale bundle after every redeploy.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif "." not in request.url.path.rsplit("/", 1)[-1]:
            # SPA routes (and index.html itself) must always revalidate so the
            # browser immediately picks up newly deployed bundles.
            response.headers["Cache-Control"] = "no-store"
        return response

    from app.api.routes.dashboard import router as dashboard_router
    from app.api.routes.inference import router as inference_router
    from app.api.routes.sites import router as sites_router

    for router in (dashboard_router, inference_router, sites_router):
        app.include_router(router, prefix="/api/v1")
    from app.api.routes.alert_failures import router as alert_failures_router
    from app.api.routes.alert_sounds import router as alert_sounds_router
    from app.api.routes.auth import router as auth_router
    from app.api.routes.camera_health import router as camera_health_router
    from app.api.routes.cameras import router as cameras_router
    from app.api.routes.health import router as health_router
    from app.api.routes.meta import router as meta_router
    from app.api.routes.provider_access import router as provider_access_router
    from app.api.routes.reports import router as reports_router
    from app.api.routes.retention import router as retention_router
    from app.api.routes.stream import router as stream_router
    from app.api.routes.violations import router as violations_router

    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(meta_router, prefix="/api/v1")
    app.include_router(health_router, prefix="/api/v1")
    app.include_router(cameras_router, prefix="/api/v1")
    app.include_router(alert_sounds_router, prefix="/api/v1")
    app.include_router(alert_failures_router, prefix="/api/v1")
    app.include_router(camera_health_router, prefix="/api/v1")
    app.include_router(violations_router, prefix="/api/v1")
    app.include_router(reports_router, prefix="/api/v1")
    app.include_router(stream_router, prefix="/api/v1")
    app.include_router(provider_access_router, prefix="/api/v1")
    app.include_router(retention_router, prefix="/api/v1")

    os.makedirs(settings.FRAMES_DIR, exist_ok=True)

    @app.get("/frames/{file_path:path}", tags=["frames"])
    async def get_violation_frame(
        file_path: str,
        request: Request,
        user: User = Depends(get_current_user_media),
        db: AsyncSession = Depends(get_db),
    ):
        normalized = file_path.replace("\\", "/").lstrip("/")
        match = _FRAME_PATH_RE.fullmatch(normalized)
        if not match or "\x00" in normalized:
            raise HTTPException(status_code=404, detail="Frame not found")

        camera = await db.get(Camera, int(match.group(1)))
        if camera is None:
            raise HTTPException(status_code=404, detail="Frame not found")
        # Evidence images follow the same site scope as the violation they belong to, from the
        # same function: this route used to compare the site and the portfolio by hand, which is
        # how it came to be the second of the four copies of the rule.
        if camera.site_id is None:
            # A camera with no site belongs to the installation: a site-confined account may not
            # claim it, and a portfolio owner has no portfolio to claim it with.
            if not in_site_scope(user, None) or requires_portfolio(user.role):
                raise HTTPException(status_code=404, detail="Frame not found")
        else:
            await require_scoped_site(camera.site_id, db, user, detail="Frame not found")
        if requires_zone(user.role) and (user.zone or "").strip():
            # And the same zone scope: a confined account may open the evidence of its own
            # zone, and a picture from the next area answers exactly like a missing file.
            from app.api.deps import zone_scope_condition

            owned = (
                await db.execute(
                    select(Violation.id)
                    .where(
                        Violation.frame_path == normalized,
                        # Same rule as the list: a row outside every zone belongs to the site, so
                        # the officer who can see it must be able to open its evidence.
                        zone_scope_condition(Violation.zone, user.zone.strip()),
                        Violation.camera_id == camera.id,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if owned is None:
                raise HTTPException(status_code=404, detail="Frame not found")

        base_dir = Path(settings.FRAMES_DIR).resolve()
        try:
            resolved = (base_dir / normalized).resolve(strict=True)
            resolved.relative_to(base_dir)
        except (OSError, RuntimeError, ValueError):
            raise HTTPException(status_code=404, detail="Frame not found") from None
        if not resolved.is_file():
            raise HTTPException(status_code=404, detail="Frame not found")

        # Looking at the evidence is part of the record: an investigation asks who saw the
        # picture, not only who resolved the violation. Throttled per person and file so a
        # gallery of thumbnails does not write a row per tile.
        await _record_evidence_view(db, request, user, normalized)

        return FileResponse(
            resolved,
            media_type="image/jpeg",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    if FRONTEND_DIST.is_dir() and (FRONTEND_DIST / "index.html").is_file():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str):
            if full_path.startswith(("api/", "frames/")):
                raise HTTPException(status_code=404, detail="Not Found")
            if full_path:
                candidate = (FRONTEND_DIST / full_path).resolve()
                if candidate.is_relative_to(FRONTEND_DIST.resolve()) and candidate.is_file():
                    return FileResponse(str(candidate))
            return FileResponse(str(FRONTEND_DIST / "index.html"))

    return app


app = create_app()
