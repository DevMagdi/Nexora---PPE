from __future__ import annotations

import asyncio
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import (
    DbId,
    apply_portfolio_scope,
    apply_site_scope,
    get_camera_manager,
    in_site_scope,
    require_visible_camera,
)
from app.camera.credential_store import effective_source_uri
from app.camera.dvr import (
    MAIN_STREAM,
    build_dvr_uri,
    dvr_fields_match,
    dvr_uri_for_existing,
)
from app.camera.manager import CameraManager
from app.camera.source_security import (
    apply_network_credentials,
    split_uri_credentials,
    validate_camera_source,
    validate_onvif_device_uri,
)
from app.camera.types import NETWORK_TYPES, RTSP_TYPES
from app.camera.zone_gate import zone_gate_counts
from app.core.auth import require_capability
from app.core.logging import get_logger
from app.core.model_status import rules_the_checkpoint_cannot_alert
from app.core.ppe import sanitize_enabled_classes
from app.core.rate_limit import get_client_ip
from app.core.zone_windows import ALWAYS, HOURS, describe, format_clock, window_from_row
from app.core.zones import WORK_ZONE, normalize_polygon, report_zone_conflicts, zone_from_row
from app.db.audit import add_audit_event, hash_identifier
from app.db.availability import RETRY_AFTER_SECONDS, database_refused_statement
from app.db.models import Camera, CameraZone, Site, User
from app.db.secret_box import credentials_are_bound, decrypt_credentials, encrypt_credentials
from app.db.session import get_db
from app.schemas.camera import (
    CameraCreate,
    CameraResponse,
    CameraUpdate,
    ZoneCreate,
    ZoneGateUpdate,
    ZoneModeUpdate,
    ZoneResponse,
    ZoneUpdate,
    ZoneWindowResponse,
)

router = APIRouter(prefix="/cameras", tags=["cameras"])

# What a source edit decided about the stored credential pair: ("set", (user, password)),
# ("keep", None) or ("clear", None). Encryption needs the row id, which a create only has
# after its first flush, so the decision travels out of the builder unencrypted.
CREDENTIALS = "_credentials"
logger = get_logger(__name__)


def _redact_source_uri(source_type: str, source_uri: str) -> str:
    if source_type == "file":
        return "Restricted video file"
    if source_type == "usb":
        return "Local development USB"
    parsed = urlsplit(source_uri)
    host = parsed.hostname or "configured camera"
    if ":" in host:
        host = f"[{host}]"
    try:
        if parsed.port:
            host = f"{host}:{parsed.port}"
    except ValueError:
        pass
    return f"{parsed.scheme}://{host}/…"


def _to_response(cam: Camera, manager: CameraManager, detector=None) -> CameraResponse:
    values = {
        field: getattr(cam, field)
        for field in CameraResponse.model_fields
        if field
        not in {
            "is_running",
            "connection_status",
            "port",
            "health",
            "zones_stale",
            "zone_missing",
            "rules_the_checkpoint_cannot_raise",
            # Derived from the loaded zones below, not from the row.
            "work_zone_missing",
            # Filled from zone_gate_drops by the route that has a session, not from the row.
            "zone_gate_dropped_last_hour",
            "zone_gate_dropped_last_day",
            # Answered by the running worker for a file replay, not stored on the camera row.
            "frames_analysed",
            "frames_total",
        }
    }
    # Stated on every response, not only on the one that saved the camera: a reload has to
    # keep saying that an enabled rule cannot fire with the weights that are installed.
    values["rules_the_checkpoint_cannot_raise"] = rules_the_checkpoint_cannot_alert(
        detector, cam.enabled_classes
    )
    health = manager.camera_health(cam.id)
    # Only a real snapshot is a response field; a manager double or a camera with no
    # worker answers None, and the response says "no live health" rather than inventing one.
    values["health"] = health if isinstance(health, dict) else None
    values["zones_stale"] = getattr(cam, "zones_stale_at", None) is not None
    # Only answered when the caller loaded the zones: a route that did not must say "not asked"
    # rather than trigger a lazy load or claim a camera has none.
    if "zones" in getattr(cam, "__dict__", {}):
        zones = list(cam.__dict__.get("zones") or [])
        values["zone_missing"] = not zones
        values["work_zone_missing"] = not any(zone.kind == WORK_ZONE for zone in zones)
    values["source_uri"] = _redact_source_uri(cam.source_type, cam.source_uri)
    status = manager.get_connection_status(cam.id)
    error = manager.get_last_error(cam.id)
    running = manager.is_running(cam.id)
    if running:
        status, error = "running", None
    elif status == "running":
        status, error = "retrying", "بانتظار إطار فيديو حديث؛ راجع حالة الاتصال."
    if status == "stopped" and cam.last_error:
        status, error = "error", cam.last_error
    values["last_error"] = error
    values["port"] = urlsplit(cam.source_uri).port if cam.source_type in NETWORK_TYPES else None
    # A manager double answers anything, so the shape is checked rather than the attribute:
    # only a real worker returns the pair, and a double's answer stays None like a live camera's.
    progress = manager.analysis_progress(cam.id) if hasattr(manager, "analysis_progress") else None
    if isinstance(progress, tuple) and len(progress) == 2:
        values["frames_analysed"], values["frames_total"] = progress
    return CameraResponse(**values, is_running=running, connection_status=status)


async def _camera_for_user(db: AsyncSession, camera_id: DbId, user: User) -> Camera:
    """The camera this account may read, or 404.

    The site and portfolio checks used to be a single site comparison written at every call
    site, so a portfolio owner (site NULL) passed all of them. One helper now loads the
    camera's site and applies the same rule the list route applies.
    """
    cam = (
        await db.execute(
            select(Camera).where(Camera.id == camera_id).options(selectinload(Camera.zones))
        )
    ).scalar_one_or_none()
    if cam is None:
        raise HTTPException(status_code=404, detail="Camera not found")
    site = await db.get(Site, cam.site_id) if cam.site_id is not None else None
    require_visible_camera(cam, user, site)
    return cam


_SOURCE_FIELDS = {
    "source_type",
    "source_uri",
    "dvr_vendor",
    "dvr_channel",
    "dvr_stream",
    "device_index",
    "port",
    "source_username",
    "source_password",
    "clear_credentials",
    "auth_mode",
    "onvif_device_uri",
}


def _same_authority(old_uri: str, new_uri: str) -> bool:
    old, new = urlsplit(old_uri), urlsplit(new_uri)
    try:
        return (old.hostname, old.port, old.scheme) == (new.hostname, new.port, new.scheme)
    except ValueError:
        return False


def _source_values(body: CameraCreate | CameraUpdate, existing: Camera | None = None) -> dict:
    kind = body.source_type or (existing.source_type if existing else None)
    changed_type = existing is not None and kind != existing.source_type
    network = kind in NETWORK_TYPES
    uri = (
        body.source_uri
        if body.source_uri is not None
        else existing.source_uri
        if existing and not changed_type
        else ""
    )
    index = (
        body.device_index
        if body.device_index is not None
        else existing.device_index
        if existing and not changed_type
        else None
    )
    auth_mode = body.auth_mode or (
        existing.auth_mode if existing and network and not changed_type else "basic"
    )
    onvif = body.onvif_device_uri
    if (
        isinstance(body, CameraUpdate)
        and "onvif_device_uri" not in body.model_fields_set
        and existing
        and network
        and not changed_type
    ):
        onvif = existing.onvif_device_uri
    if not network:
        if (
            body.port is not None
            or body.source_username is not None
            or body.source_password is not None
            or body.clear_credentials
            or onvif
            or auth_mode != "basic"
        ):
            raise ValueError("Network/authentication fields are not valid for file/USB sources")
        auth_mode, onvif = "basic", None
    else:
        if body.device_index is not None:
            raise ValueError("Device index is only valid for USB")
        index = None
        if kind in RTSP_TYPES and auth_mode != "basic":
            raise ValueError(
                "HTTP auth_mode is only valid for HTTP MJPEG/HLS; RTSP negotiates camera authentication automatically"
            )
        if body.clear_credentials and (
            body.source_username is not None or body.source_password is not None
        ):
            raise ValueError("Do not replace and clear credentials in the same request")
        uri = apply_network_credentials(
            uri,
            port=body.port,
            username=body.source_username,
            password=body.source_password.get_secret_value()
            if body.source_password is not None
            else None,
            clear=body.clear_credentials,
            replace_port=existing is not None and body.source_uri is None,
        )
    dvr_values = {"dvr_vendor": None, "dvr_channel": None, "dvr_stream": None}
    if kind == "dvr":
        dvr_vendor = body.dvr_vendor or (
            existing.dvr_vendor if existing is not None and not changed_type else None
        )
        dvr_channel = (
            body.dvr_channel
            if body.dvr_channel is not None
            else (existing.dvr_channel if existing is not None and not changed_type else None)
        )
        dvr_stream = (
            body.dvr_stream
            or (existing.dvr_stream if existing is not None and not changed_type else None)
            or MAIN_STREAM
        )
        if not dvr_vendor or dvr_channel is None:
            raise ValueError("مصدر الـDVR يحتاج نوع الجهاز ورقم القناة.")
        if body.source_uri is None and existing is not None and not changed_type:
            # Only the channel or the profile changed: keep the DVR address on the row.
            uri = dvr_uri_for_existing(existing.source_uri, dvr_vendor, dvr_channel, dvr_stream)
        elif not dvr_fields_match(uri, dvr_vendor, dvr_channel, dvr_stream):
            # The path is derived, never trusted: a substream URL submitted as "main"
            # would silently halve the size of every person in frame.
            expected = build_dvr_uri(
                dvr_vendor,
                urlsplit(uri).hostname or "",
                urlsplit(uri).port,
                dvr_channel,
                dvr_stream,
            )
            raise ValueError(f"عنوان القناة لا يطابق الحقول المختارة؛ المتوقع: {expected}")
        dvr_values = {
            "dvr_vendor": dvr_vendor,
            "dvr_channel": dvr_channel,
            "dvr_stream": dvr_stream,
        }
    elif body.dvr_vendor or body.dvr_channel is not None or body.dvr_stream:
        raise ValueError("حقول الـDVR لا تُستخدم إلا مع مصدر قناة DVR.")
    if kind == "usb" and body.source_uri is not None:
        raise ValueError("USB does not accept a source URI")
    if kind != "usb" and body.device_index is not None:
        raise ValueError("Device index is only valid for USB")
    uri = validate_camera_source(kind, uri, device_index=index)
    # Persist a clean URI and the credential pair separately, encrypted.
    uri, credential_user, credential_password = split_uri_credentials(uri)
    onvif = validate_onvif_device_uri(onvif, kind) if network else None
    if credential_user or credential_password:
        credentials = ("set", (credential_user, credential_password))
    elif (
        existing is not None
        and not changed_type
        and not body.clear_credentials
        and body.source_username is None
        and body.source_password is None
        and _same_authority(existing.source_uri, uri)
    ):
        # Editing the path of the same camera must not silently drop the stored
        # password. A different host or port does not inherit it: a credential is
        # never sent to a device it was not entered for.
        credentials = ("keep", None)
    else:
        credentials = ("clear", None)
    return {
        "source_type": kind,
        "source_uri": uri,
        CREDENTIALS: credentials,
        "device_index": index if kind == "usb" else None,
        "auth_mode": auth_mode,
        "onvif_device_uri": onvif,
        **dvr_values,
    }


async def _validate_site(
    db: AsyncSession, site_id: int | None, user: User, *, creating: bool
) -> int | None:
    """Resolve the site a camera write belongs to, and refuse anything outside the account's own.

    A scoped account may only write cameras on its own site. A create that names no site is
    bound to the account's site instead of being left unscoped, because an unscoped camera is
    visible to every site; a later attempt to move a camera off the account's site, including
    to no site at all, is refused rather than reinterpreted.
    """
    if user.site_id is not None:
        if site_id is not None and not in_site_scope(user, site_id):
            raise HTTPException(status_code=403, detail="Camera belongs to another site")
        if site_id is None and not creating:
            raise HTTPException(status_code=403, detail="Camera belongs to another site")
        if await db.get(Site, user.site_id) is None:
            raise HTTPException(status_code=422, detail="Industrial site not found")
        return user.site_id
    if site_id is not None and await db.get(Site, site_id) is None:
        raise HTTPException(status_code=422, detail="Industrial site not found")
    return site_id


async def _audit(
    request: Request,
    db: AsyncSession,
    action: str,
    user: User,
    camera: Camera,
    changed_fields: list[str] | None = None,
) -> None:
    details = {"site_id": camera.site_id, "source_type": camera.source_type}
    if changed_fields:
        details["changed_fields"] = changed_fields
    await add_audit_event(
        db,
        action,
        actor_user_id=user.id,
        target_type="camera",
        target_id=camera.id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details=details,
    )


def _refused_statement_target(exc: DBAPIError) -> str | None:
    """The table the refused statement was reading, when the driver kept the statement.

    "A privilege is missing" with no object sends an operator to read the grant list by hand.
    The statement is in the error the driver raised, so the name of the thing that was refused
    is available - and when it is not, saying nothing is better than naming the wrong one.
    """
    statement = " ".join(str(getattr(exc, "statement", "") or "").split())
    match = re.search(r"\bFROM\s+([A-Za-z_][A-Za-z0-9_]*)", statement, re.IGNORECASE)
    return match.group(1) if match else None


@router.get("", response_model=list[CameraResponse])
async def list_cameras(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("view_live")),
):
    q = apply_site_scope(select(Camera), user)
    q = apply_portfolio_scope(q, user, Camera.site_id)
    # The zones come with the cameras in one query: the response has to say whether a camera has
    # a work zone drawn, and asking that per camera would be a query per camera, while touching
    # the relationship lazily inside a sync response builder is how MissingGreenlet happens.
    q = q.options(selectinload(Camera.zones))
    try:
        result = await db.execute(q)
        cameras = result.scalars().all()
        counts = await zone_gate_counts(db, [cam.id for cam in cameras])
    except DBAPIError as exc:
        if not database_refused_statement(exc):
            raise
        target = _refused_statement_target(exc)
        # The database is up and answering; it refused this statement because the role the API
        # runs as has no grant on cameras. Readiness already reports the camera list as
        # unavailable in that state, so the console gets the same answer instead of a 500: a
        # state with a reason. 503 rather than 403 because the caller's credential is not the
        # problem - 403 would send a site administrator to check their own permissions - and
        # the grant can be restored without a restart, which is what Retry-After says.
        return JSONResponse(
            status_code=503,
            content={
                "detail": (
                    "The camera list cannot be read: the database role this API runs as lacks "
                    "a privilege the query needs"
                    + (f" on {target}" if target else "")
                    + ". Nothing was changed; this clears when the grant is restored."
                ),
                # The same three keys the outage handler answers with, so the console reads one
                # shape whether the refusal came from this route or from an endpoint with no
                # guard of its own.
                "status": "unavailable",
                "database": "ok",
                "cameras": "unavailable",
                "reason": "permission_denied",
            },
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        )
    manager: CameraManager = get_camera_manager(request)
    detector = getattr(request.app.state, "detector", None)
    responses = []
    for cam in cameras:
        response = _to_response(cam, manager, detector)
        camera_counts = counts.get(cam.id) or {}
        response.zone_gate_dropped_last_hour = camera_counts.get("last_hour", 0)
        response.zone_gate_dropped_last_day = camera_counts.get("last_day", 0)
        responses.append(response)
    return responses


@router.post("", response_model=CameraResponse, status_code=201)
async def create_camera(
    body: CameraCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_cameras")),
):
    site_id = await _validate_site(db, body.site_id, user, creating=True)
    try:
        source_values = _source_values(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    credential_action, credential_pair = source_values.pop(CREDENTIALS)

    enabled = sanitize_enabled_classes(body.enabled_classes)
    cam = Camera(
        name=body.name.strip(),
        **source_values,
        site_id=site_id,
        enabled_classes=enabled,
    )
    db.add(cam)
    await db.flush()
    if credential_action == "set":
        cam.source_credentials_enc = encrypt_credentials(
            credential_pair[0], credential_pair[1], camera_id=cam.id
        )
        await db.flush()
    await _audit(request, db, "camera.created", user, cam)
    await db.commit()
    await db.refresh(cam)

    manager: CameraManager = get_camera_manager(request)
    return _to_response(cam, manager, getattr(request.app.state, "detector", None))


@router.get("/{camera_id}", response_model=CameraResponse)
async def get_camera(
    camera_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    # The same capability the list route requires: an auditor and a contractor user do not
    # hold view_live, and reading one camera by id is reading the live installation.
    user: User = Depends(require_capability("view_live")),
):
    cam = await _camera_for_user(db, camera_id, user)
    response = _to_response(
        cam, get_camera_manager(request), getattr(request.app.state, "detector", None)
    )
    camera_counts = (await zone_gate_counts(db, [cam.id])).get(cam.id) or {}
    response.zone_gate_dropped_last_hour = camera_counts.get("last_hour", 0)
    response.zone_gate_dropped_last_day = camera_counts.get("last_day", 0)
    return response


@router.put("/{camera_id}", response_model=CameraResponse)
async def update_camera(
    camera_id: DbId,
    body: CameraUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_cameras")),
):
    cam = await _camera_for_user(db, camera_id, user)

    changes: list[str] = []
    if "site_id" in body.model_fields_set:
        cam.site_id = await _validate_site(db, body.site_id, user, creating=False)
        changes.append("site_id")
    if body.name is not None:
        cam.name = body.name.strip()
        changes.append("name")
    source_changes = _SOURCE_FIELDS.intersection(body.model_fields_set)
    if source_changes:
        try:
            values = _source_values(body, cam)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        credential_action, credential_pair = values.pop(CREDENTIALS)
        for field, value in values.items():
            setattr(cam, field, value)
        if credential_action == "set":
            cam.source_credentials_enc = encrypt_credentials(
                credential_pair[0], credential_pair[1], camera_id=cam.id
            )
        elif credential_action == "clear":
            cam.source_credentials_enc = None
        elif cam.source_credentials_enc and not credentials_are_bound(cam.source_credentials_enc):
            # Kept, but written before values were sealed to a row: rebind it now that the
            # camera id is known, so a later copy of this row cannot open on another camera.
            username, password = decrypt_credentials(cam.source_credentials_enc, camera_id=cam.id)
            cam.source_credentials_enc = encrypt_credentials(username, password, camera_id=cam.id)
        changes.extend(sorted(source_changes))
    if body.enabled_classes is not None:
        cam.enabled_classes = sanitize_enabled_classes(body.enabled_classes)
        changes.append("enabled_classes")

    manager: CameraManager = get_camera_manager(request)
    if source_changes:
        await manager.stop_camera(camera_id)
        cam.is_active = False
        cam.last_error = None
    # Record field names only; a changed source URI may contain camera credentials.
    await _audit(request, db, "camera.updated", user, cam, changed_fields=changes)
    await db.commit()
    await db.refresh(cam)

    manager: CameraManager = get_camera_manager(request)
    manager.update_enabled_classes(camera_id, cam.enabled_classes)
    return _to_response(cam, manager, getattr(request.app.state, "detector", None))


@router.delete("/{camera_id}", status_code=204)
async def delete_camera(
    camera_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_cameras")),
):
    cam = await _camera_for_user(db, camera_id, user)

    manager: CameraManager = get_camera_manager(request)
    await manager.stop_camera(camera_id)
    await _audit(request, db, "camera.deleted", user, cam)
    await db.delete(cam)
    await db.commit()


@router.post("/{camera_id}/start")
async def start_camera(
    camera_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_cameras")),
):
    cam = await _camera_for_user(db, camera_id, user)

    manager: CameraManager = get_camera_manager(request)
    zone_rows = (
        (await db.execute(select(CameraZone).where(CameraZone.camera_id == camera_id)))
        .scalars()
        .all()
    )
    # The whole row travels, not just the polygon: the name is what the violation and the
    # alert say instead of "المنطقة 3", and a restricted zone's hours are what decides
    # whether it is armed at all. Built here field by field, this list disagreed with the one
    # the service builds on restart, and a zone handed over without its hours is an armed
    # zone: a closed area alerted until the next reboot.
    #
    # A row that cannot be read is a data problem the operator has to see, not a traceback.
    # zone_from_row validates the polygon and the window, and both live in the database, so a
    # corrupt row used to answer 500 at the moment somebody pressed تشغيل المصدر - which says
    # nothing about which zone is bad. The answer names the row and the camera is left exactly
    # as it was: a camera that is already running keeps its row and its worker, and a stopped
    # one records why it did not start. The zone edit push path answers the same ValueError by
    # keeping the zones it has.
    zone_objects = []
    for row in zone_rows:
        if not row.is_enabled:
            continue
        try:
            zone_objects.append(zone_from_row(row))
        except ValueError:
            message = (
                f"تعذّر تشغيل الكاميرا: المنطقة المحفوظة #{row.id} لا يمكن قراءتها. "
                "افتح مناطق هذه الكاميرا وأعد رسم المنطقة أو احذفها، ثم شغّلها من جديد."
            )
            # Read before the camera is marked active, so a start that does not happen writes
            # nothing: marking it active and then refusing left the row claiming a worker that
            # was never started.
            if not manager.is_running(camera_id):
                cam.is_active = False
                cam.last_error = message
                await db.commit()
            raise HTTPException(status_code=422, detail=message) from None

    # Persist restart intent before processing starts. A short video may reach
    # EOF immediately; its worker must be the final writer of inactive state.
    cam.is_active = True
    cam.last_error = None
    await db.commit()
    # The drawing is checked here too: a contradiction saved before this start is still a
    # contradiction, and the operator hears about it now rather than at the next zone edit.
    report_zone_conflicts(camera_id, zone_objects)
    try:
        ok = await manager.start_camera(
            camera_id,
            cam.source_type,
            effective_source_uri(cam),
            cam.enabled_classes,
            **({"auth_mode": cam.auth_mode} if cam.auth_mode != "basic" else {}),
            zones=zone_objects,
            zone_mode=getattr(cam, "zone_mode", "whole_frame"),
            zone_gate_mode=getattr(cam, "zone_gate_mode", "anchored"),
        )
    except (ValueError, asyncio.CancelledError) as exc:
        cam.is_active = False
        if isinstance(exc, asyncio.CancelledError):
            await db.commit()
            raise
        # Native exceptions may contain credential-bearing URLs. Return only our safe status.
        cam.last_error = (
            manager.get_last_error(camera_id)
            or "تعذّر تشغيل الكاميرا؛ راجع المصدر والصلاحيات وسياسة الشبكة."
        )
        await db.commit()
        raise HTTPException(status_code=400, detail=cam.last_error) from None

    if not ok:
        cam.is_active = False
        cam.last_error = (
            manager.get_last_error(camera_id)
            or "تعذّر فتح المصدر؛ راجع العنوان والمصادقة وتوفّر الفيديو."
        )
        await db.commit()
        raise HTTPException(status_code=400, detail=cam.last_error)

    await _audit(request, db, "camera.started", user, cam)
    await db.commit()
    return {"status": "started", "camera_id": camera_id}


@router.post("/{camera_id}/stop")
async def stop_camera(
    camera_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_cameras")),
):
    cam = await _camera_for_user(db, camera_id, user)

    manager: CameraManager = get_camera_manager(request)
    await manager.stop_camera(camera_id)
    cam.is_active = False
    cam.last_error = None
    await _audit(request, db, "camera.stopped", user, cam)
    await db.commit()
    return {"status": "stopped", "camera_id": camera_id}


# ---------------------------------------------------------------------------
# Zones: where a PPE violation is allowed to count
# ---------------------------------------------------------------------------


async def _zone_camera(db: AsyncSession, camera_id: DbId, user: User) -> Camera:
    return await _camera_for_user(db, camera_id, user)


def _window_response(zone: CameraZone) -> ZoneWindowResponse | None:
    """The stored window as the editor shows it, or None for a zone armed round the clock."""
    window = window_from_row(zone)
    if window is None:
        return None
    return ZoneWindowResponse(
        mode=window.mode,
        days=list(window.days),
        start=format_clock(window.start),
        end=format_clock(window.end),
        summary=describe(window),
    )


def _zone_response(zone: CameraZone) -> ZoneResponse:
    return ZoneResponse(
        id=zone.id,
        camera_id=zone.camera_id,
        name=zone.name,
        kind=zone.kind,
        polygon=zone.polygon,
        is_enabled=zone.is_enabled,
        window=_window_response(zone),
        vest_colour=zone.vest_colour,
        vest_tolerance_degrees=zone.vest_tolerance_degrees,
    )


def _stored_window(payload) -> dict:
    """The columns a zone row carries for its window, from the validated request."""
    window = payload.to_window() if payload is not None else None
    if window is None:
        return {
            "window_mode": ALWAYS,
            "window_days": None,
            "window_start": None,
            "window_end": None,
        }
    return {
        "window_mode": HOURS,
        "window_days": list(window.days),
        "window_start": format_clock(window.start),
        "window_end": format_clock(window.end),
    }


async def _push_zones(db: AsyncSession, camera_id: DbId, request: Request) -> None:
    """Hand the camera's enabled zones to its running worker.

    Without this a new polygon only takes effect at the next restart, which is the same as
    asking a supervisor to restart the plant after every drawing change. A camera that is not
    running has no entry and the call is a no-op: the worker loads the zones when it starts.
    """
    rows = (
        (
            await db.execute(
                select(CameraZone).where(
                    CameraZone.camera_id == camera_id,
                    CameraZone.is_enabled == True,  # noqa: E712
                )
            )
        )
        .scalars()
        .all()
    )
    try:
        zones = [zone_from_row(row) for row in rows]
    except ValueError as exc:
        # A stored polygon that cannot be read is a data problem, not a reason to report the
        # write that already succeeded as a failure. The worker keeps the zones it has, and
        # the next start refuses the bad row loudly instead of running on a guess.
        logger.error(
            "Camera %d: stored zones could not be loaded (%s); the running worker keeps its "
            "current zones",
            camera_id,
            type(exc).__name__,
        )
        return
    manager: CameraManager = get_camera_manager(request)
    manager.set_zones(camera_id, zones)
    report_zone_conflicts(camera_id, zones)


@router.get("/{camera_id}/zones", response_model=list[ZoneResponse])
async def list_zones(
    camera_id: DbId,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_zones")),
):
    await _zone_camera(db, camera_id, user)
    rows = (
        (
            await db.execute(
                select(CameraZone).where(CameraZone.camera_id == camera_id).order_by(CameraZone.id)
            )
        )
        .scalars()
        .all()
    )
    return [_zone_response(row) for row in rows]


@router.post("/{camera_id}/zones", response_model=ZoneResponse, status_code=201)
async def create_zone(
    camera_id: DbId,
    payload: ZoneCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_zones")),
):
    await _zone_camera(db, camera_id, user)
    polygon = normalize_polygon(payload.polygon)
    zone = CameraZone(
        camera_id=camera_id,
        name=payload.name,
        kind=payload.kind,
        polygon=[list(point) for point in polygon],
        is_enabled=payload.is_enabled,
        vest_colour=payload.vest_colour,
        vest_tolerance_degrees=payload.vest_tolerance_degrees,
        **_stored_window(payload.window),
    )
    db.add(zone)
    await add_audit_event(
        db,
        "camera_zone_create",
        actor_user_id=user.id,
        target_type="camera",
        target_id=camera_id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={
            "kind": payload.kind,
            "zone": payload.name,
            "window": _stored_window(payload.window)["window_mode"],
            "vest_colour": payload.vest_colour,
            "vest_tolerance_degrees": payload.vest_tolerance_degrees,
        },
    )
    await db.commit()
    await db.refresh(zone)
    await _push_zones(db, camera_id, request)
    return _zone_response(zone)


@router.delete("/{camera_id}/zones/{zone_id}", status_code=204)
async def delete_zone(
    camera_id: DbId,
    zone_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_zones")),
):
    await _zone_camera(db, camera_id, user)
    zone = await db.get(CameraZone, zone_id)
    if zone is None or zone.camera_id != camera_id:
        raise HTTPException(status_code=404, detail="Zone not found")
    await db.delete(zone)
    await add_audit_event(
        db,
        "camera_zone_delete",
        actor_user_id=user.id,
        target_type="camera",
        target_id=camera_id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"zone_id": zone_id},
    )
    await db.commit()
    await _push_zones(db, camera_id, request)
    return None


@router.patch("/{camera_id}/zones/{zone_id}", response_model=ZoneResponse)
async def update_zone(
    camera_id: DbId,
    zone_id: DbId,
    payload: ZoneUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_zones")),
):
    """Rename a zone, arm or disarm it, or change the hours a restricted zone is armed for."""
    await _zone_camera(db, camera_id, user)
    zone = await db.get(CameraZone, zone_id)
    if zone is None or zone.camera_id != camera_id:
        raise HTTPException(status_code=404, detail="Zone not found")
    # The audit row carries the old and the new value of everything this request changes:
    # whoever may change the colour of the vest that opens the lock has to be answerable for
    # what it was before.
    before = {
        "name": zone.name,
        "is_enabled": zone.is_enabled,
        "vest_colour": zone.vest_colour,
        "vest_tolerance_degrees": zone.vest_tolerance_degrees,
        "window_mode": zone.window_mode,
        "window_days": list(zone.window_days or []),
        "window_start": zone.window_start,
        "window_end": zone.window_end,
    }
    if payload.name is not None:
        zone.name = payload.name
    if payload.is_enabled is not None:
        zone.is_enabled = payload.is_enabled
    if payload.vest_colour is not None or payload.vest_tolerance_degrees is not None:
        if zone.kind != "restricted":
            raise HTTPException(
                status_code=422, detail="Only a restricted zone carries a vest colour"
            )
        if payload.vest_colour is not None:
            zone.vest_colour = payload.vest_colour
        if payload.vest_tolerance_degrees is not None:
            zone.vest_tolerance_degrees = payload.vest_tolerance_degrees
    if payload.window is not None:
        if zone.kind != "restricted":
            raise HTTPException(
                status_code=422, detail="Only a restricted zone carries a window of hours"
            )
        for column, value in _stored_window(payload.window).items():
            setattr(zone, column, value)
    after = {
        "name": zone.name,
        "is_enabled": zone.is_enabled,
        "vest_colour": zone.vest_colour,
        "vest_tolerance_degrees": zone.vest_tolerance_degrees,
        "window_mode": zone.window_mode,
        "window_days": list(zone.window_days or []),
        "window_start": zone.window_start,
        "window_end": zone.window_end,
    }
    changed = {k: {"from": before[k], "to": after[k]} for k in after if before[k] != after[k]}
    await add_audit_event(
        db,
        "camera_zone_update",
        actor_user_id=user.id,
        target_type="camera",
        target_id=camera_id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"zone_id": zone_id, "zone": zone.name, "changed": changed},
    )
    await db.commit()
    await db.refresh(zone)
    await _push_zones(db, camera_id, request)
    return _zone_response(zone)


@router.patch("/{camera_id}/zone-mode", response_model=CameraResponse)
async def set_zone_mode(
    camera_id: DbId,
    payload: ZoneModeUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_zones")),
):
    cam = await _zone_camera(db, camera_id, user)
    cam.zone_mode = payload.zone_mode
    await add_audit_event(
        db,
        "camera_zone_mode",
        actor_user_id=user.id,
        target_type="camera",
        target_id=camera_id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"zone_mode": payload.zone_mode},
    )
    await db.commit()
    await db.refresh(cam)
    manager: CameraManager = get_camera_manager(request)
    return _to_response(cam, manager, getattr(request.app.state, "detector", None))


@router.patch("/{camera_id}/zone-gate", response_model=CameraResponse)
async def set_zone_gate_mode(
    camera_id: DbId,
    payload: ZoneGateUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("manage_zones")),
):
    """Choose what this camera does with a PPE box that has no person to anchor it to.

    Separate from zone-mode on purpose: zone-mode answers "what does a camera with no zone
    do", this answers "what does a camera do when it can see the vest but not the person".
    The default is the behaviour every existing camera already has.
    """
    cam = await _zone_camera(db, camera_id, user)
    cam.zone_gate_mode = payload.zone_gate_mode
    await add_audit_event(
        db,
        "camera_zone_gate_mode",
        actor_user_id=user.id,
        target_type="camera",
        target_id=camera_id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"zone_gate_mode": payload.zone_gate_mode},
    )
    await db.commit()
    await db.refresh(cam)
    manager: CameraManager = get_camera_manager(request)
    # Applied to the running worker so the choice takes effect on the next frame instead of
    # on the next restart.
    manager.set_zone_gate_mode(camera_id, payload.zone_gate_mode)
    return _to_response(cam, manager, getattr(request.app.state, "detector", None))
