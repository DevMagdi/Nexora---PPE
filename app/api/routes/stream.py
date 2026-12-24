from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import camera_visible, get_camera_manager, require_visible_camera
from app.camera.manager import CameraManager
from app.core.auth import decode_token_payload, media_cookie_name, require_media_capability
from app.core.config import settings
from app.core.logging import get_logger
from app.core.roles import VIEW_LIVE, can
from app.db.models import Camera, User
from app.db.session import AsyncSessionLocal, get_db

logger = get_logger(__name__)
router = APIRouter(tags=["stream"])
MEDIA_SESSION_REVALIDATE_SECONDS = 5.0


_LOOPBACK_HOSTNAMES = {"localhost", "127.0.0.1", "::1"}


def _origin_parts(origin: str) -> tuple[str, str]:
    """Return ``(scheme, hostname)`` for a browser Origin header value."""
    try:
        parsed = urlsplit(origin)
        # ``.port`` raises ValueError for malformed ports such as
        # ``localhost:8000.attacker.invalid``; such origins are rejected.
        _ = parsed.port
    except ValueError:
        return "", ""
    hostname = (parsed.hostname or "").strip().lower()
    if hostname.startswith("[") and hostname.endswith("]"):
        hostname = hostname[1:-1]
    return parsed.scheme.strip().lower(), hostname


def _host_header_hostname(websocket: WebSocket) -> str:
    """Hostname portion of the Host header, tolerating ports and IPv6 brackets."""
    raw = websocket.headers.get("host", "").strip().lower()
    if not raw:
        return ""
    if raw.startswith("["):
        end = raw.find("]")
        return raw[1:end] if end != -1 else raw.strip("[]")
    if raw.count(":") == 1:
        return raw.rsplit(":", 1)[0]
    return raw


def _websocket_origin_is_allowed(websocket: WebSocket, origin: str) -> bool:
    normalized_origin = origin.rstrip("/").lower()
    if normalized_origin in {value.rstrip("/").lower() for value in settings.cors_origins}:
        return True

    scheme, origin_host = _origin_parts(normalized_origin)
    if scheme not in {"http", "https"} or not origin_host:
        return False

    request_host = _host_header_hostname(websocket)
    if not request_host:
        return False

    # A dashboard served by FastAPI (rather than Vite) is same-origin with the
    # API and should not need to duplicate its own URL in CORS_ORIGINS.
    if origin_host == request_host:
        return True

    # The dashboard is routinely opened through a different loopback alias
    # than the one the browser resolves for the API host (page on
    # http://localhost:8000 connecting to ws://127.0.0.1:8000, or vice versa).
    # Both names refer to the same machine, so they share the same trust
    # level; cross-site origins still fail the hostname comparison above.
    return origin_host in _LOOPBACK_HOSTNAMES and request_host in _LOOPBACK_HOSTNAMES


async def _media_session_is_current(user_id: int, token_version: int, session_id: str) -> bool:
    """Whether the session behind a stream is still the account's live session.

    The access path revalidates the session row on every request; a stream that checked only
    ``is_active`` and the token version kept running for a device whose session had been
    revoked, and a revoked media token could open a new stream.
    """
    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
        if not (
            user is not None
            and user.is_active
            and not user.must_change_password
            and user.token_version == token_version
        ):
            return False
        return await _session_row_is_live(db, user, session_id)


async def _session_row_is_live(db: AsyncSession, user: User, session_id: str) -> bool:
    """The session row a media token names must still be open for this account."""
    from app.db.models import UserSession

    if not session_id:
        return False
    session = await db.get(UserSession, session_id)
    if session is None or session.user_id != user.id or session.revoked_at is not None:
        return False
    now = datetime.now(UTC).replace(tzinfo=None)
    return not (session.expires_at is not None and session.expires_at <= now)


async def _mjpeg_generator(
    manager: CameraManager,
    camera_id: int,
    request: Request,
    user_id: int,
    token_version: int,
    session_id: str,
):
    boundary = b"--frame"
    last_seq = -1
    first_frame_sent = False
    media_expires_at = getattr(request.state, "media_expires_at", None)
    last_session_check = time.monotonic()
    try:
        while manager.is_running(camera_id):
            if media_expires_at and datetime.now(UTC) >= media_expires_at:
                break
            if time.monotonic() - last_session_check >= MEDIA_SESSION_REVALIDATE_SECONDS:
                if not await _media_session_is_current(user_id, token_version, session_id):
                    break
                last_session_check = time.monotonic()
            if await request.is_disconnected():
                break
            frame, seq = manager.get_latest_frame_with_seq(camera_id)
            if frame and seq != last_seq:
                last_seq = seq
                if not first_frame_sent:
                    first_frame_sent = True
                    logger.info("MJPEG stream sent its first frame (camera_id=%s)", camera_id)
                yield (
                    boundary
                    + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(frame)).encode()
                    + b"\r\n\r\n"
                    + frame
                    + b"\r\n"
                )
            await asyncio.sleep(settings.STREAM_FPS_DELAY_SECONDS)
    finally:
        logger.info("MJPEG stream ended (camera_id=%s)", camera_id)


@router.get("/stream/{camera_id}")
async def mjpeg_stream(
    camera_id: int,
    request: Request,
    user: User = Depends(require_media_capability(VIEW_LIVE)),
    db: AsyncSession = Depends(get_db),
):
    cam = await db.get(Camera, camera_id)
    if cam is None:
        raise HTTPException(status_code=404, detail="Camera not found")
    require_visible_camera(cam, user)

    manager: CameraManager = get_camera_manager(request)
    if not manager.is_running(camera_id):
        logger.warning("MJPEG request rejected: camera_id=%s has no live frames", camera_id)
        raise HTTPException(status_code=404, detail="Camera not running")

    logger.info("MJPEG client connected to live camera (camera_id=%s)", camera_id)
    return StreamingResponse(
        _mjpeg_generator(
            manager,
            camera_id,
            request,
            user.id,
            user.token_version,
            getattr(request.state, "media_session_id", ""),
        ),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "private, no-store",
            "X-Accel-Buffering": "no",
            "Referrer-Policy": "no-referrer",
        },
    )


@router.websocket("/ws/{camera_id}")
async def websocket_stream(websocket: WebSocket, camera_id: int):
    if (
        settings.APP_ENV == "prod"
        and websocket.url.scheme != "wss"
        and websocket.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
        != "https"
    ):
        logger.warning("Rejected insecure WebSocket for camera_id=%s in production", camera_id)
        await websocket.close(code=1008, reason="Secure WebSocket required")
        return

    origin = websocket.headers.get("origin")
    if origin and not _websocket_origin_is_allowed(websocket, origin):
        logger.warning(
            "Rejected WebSocket for camera_id=%s: untrusted origin (origin=%s host=%s)",
            camera_id,
            origin,
            websocket.headers.get("host", ""),
        )
        await websocket.close(code=1008, reason="Untrusted origin")
        return

    # Browsers attach HttpOnly cookies automatically. Never accept a token from
    # the query string: URLs are commonly copied to browser/proxy access logs.
    token = websocket.cookies.get(media_cookie_name(), "")
    try:
        payload = decode_token_payload(token, expected_type="media")
    except HTTPException:
        logger.warning(
            "Rejected WebSocket for camera_id=%s: missing or invalid media session", camera_id
        )
        await websocket.close(code=1008, reason="Invalid or missing media session")
        return

    session_id = str(payload.get("sid", ""))
    async with AsyncSessionLocal() as db:
        user = await db.get(User, int(payload["sub"]))
        cam = await db.get(Camera, camera_id)
        if (
            user is None
            or not user.is_active
            or user.must_change_password
            or user.token_version != int(payload.get("ver", 0))
            or cam is None
            or not camera_visible(user, cam)
            or not can(user.role, VIEW_LIVE)
            or not await _session_row_is_live(db, user, session_id)
        ):
            logger.warning(
                "Rejected WebSocket for camera_id=%s: invalid session or camera", camera_id
            )
            await websocket.close(code=1008, reason="Invalid session or camera")
            return

    manager: CameraManager = websocket.app.state.camera_manager
    if not manager.is_running(camera_id):
        logger.warning("Rejected WebSocket for camera_id=%s: no live camera frames", camera_id)
        await websocket.close(code=1008, reason="Camera not running")
        return

    media_expires_at = datetime.fromtimestamp(float(payload["exp"]), UTC)
    token_version = int(payload.get("ver", 0))
    last_session_check = time.monotonic()
    # Authentication, activity, token version, camera existence, and
    # camera state are checked before the WebSocket handshake is accepted.
    await websocket.accept()
    logger.info("WebSocket connected to live camera stream (camera_id=%s)", camera_id)
    q = manager.subscribe(camera_id)
    close_reason: str | None = None
    try:
        initial_counts = manager.get_latest_counts(camera_id)
        if initial_counts:
            await websocket.send_text(json.dumps(initial_counts))

        while manager.is_running(camera_id) and datetime.now(UTC) < media_expires_at:
            if time.monotonic() - last_session_check >= MEDIA_SESSION_REVALIDATE_SECONDS:
                if not await _media_session_is_current(user.id, token_version, session_id):
                    close_reason = "Media session revoked"
                    break
                last_session_check = time.monotonic()
            try:
                data = await asyncio.wait_for(q.get(), timeout=5.0)
                await websocket.send_text(json.dumps(data))
            except TimeoutError:
                await websocket.send_text(json.dumps({"ping": True}))
        if datetime.now(UTC) >= media_expires_at:
            close_reason = "Media session expired"
        if close_reason:
            await websocket.close(code=1008, reason=close_reason)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.warning("WebSocket stream ended unexpectedly for camera_id=%s", camera_id)
    finally:
        manager.unsubscribe(camera_id, q)
        logger.info("WebSocket disconnected from live camera stream (camera_id=%s)", camera_id)
