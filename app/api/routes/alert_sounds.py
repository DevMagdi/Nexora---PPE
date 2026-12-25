from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import apply_site_scope
from app.core.alert_sounds import (
    SoundOverride,
    alert_type_catalogue,
    resolve_alert_sound,
    sound_catalogue,
    validate_alert_type,
    validate_sound,
)
from app.core.auth import get_current_user, require_capability
from app.core.ppe import PPE_CLASSES, supported_negative_rules
from app.core.rate_limit import get_client_ip
from app.core.roles import (
    MANAGE_ALERT_SOUNDS,
    PLATFORM_ADMIN,
    ROLES,
    can,
    normalise_role,
)
from app.db.audit import add_audit_event, hash_identifier
from app.db.models import AlertSoundSetting, Camera, Site, User
from app.db.session import get_db
from app.schemas.alert_sound import (
    AlertSoundEntry,
    AlertSoundSettings,
    AlertSoundUpsert,
    EffectiveSound,
)

router = APIRouter(prefix="/alert-sounds", tags=["alert sounds"])

# Who may write the sound matrix, read from the capability table rather than restated here: a
# second list of role names is a second answer to "what is a supervisor allowed to do".
WRITE_ROLES = tuple(role for role in ROLES if can(role, MANAGE_ALERT_SOUNDS))


def _entry(row: AlertSoundSetting) -> AlertSoundEntry:
    return AlertSoundEntry(
        scope=row.scope,  # type: ignore[arg-type]
        site_id=row.site_id,
        camera_id=row.camera_id,
        alert_type=row.alert_type,
        sound=row.sound,
        enabled=row.enabled,
        updated_at=row.updated_at,
    )


def _override(row: AlertSoundSetting) -> SoundOverride:
    return SoundOverride(
        scope=row.scope,
        alert_type=row.alert_type,
        sound=row.sound,
        enabled=row.enabled,
        site_id=row.site_id,
        camera_id=row.camera_id,
    )


async def _visible_cameras(db: AsyncSession, user: User) -> list[Camera]:
    query = apply_site_scope(select(Camera).order_by(Camera.name), user)
    return list((await db.execute(query)).scalars().all())


async def _visible_sites(db: AsyncSession, user: User) -> list[Site]:
    query = select(Site).order_by(Site.name)
    if user.site_id is not None:
        query = query.where(Site.id == user.site_id)
    return list((await db.execute(query)).scalars().all())


async def _overrides(db: AsyncSession, user: User) -> list[AlertSoundSetting]:
    """Rows this account may see: tenant defaults plus its own site and cameras."""
    cameras = await _visible_cameras(db, user)
    query = select(AlertSoundSetting).order_by(
        AlertSoundSetting.alert_type, AlertSoundSetting.scope
    )
    if user.site_id is None:
        return list((await db.execute(query)).scalars().all())
    camera_ids = [camera.id for camera in cameras]
    query = query.where(
        ((AlertSoundSetting.scope == "site") & (AlertSoundSetting.site_id == user.site_id))
        | (AlertSoundSetting.scope == "default")
        | (
            (AlertSoundSetting.scope == "camera")
            & (AlertSoundSetting.camera_id.in_(camera_ids or [-1]))
        )
    )
    return list((await db.execute(query)).scalars().all())


def _supported_rules(request: Request) -> frozenset[str] | None:
    """Which negative rules the loaded checkpoint can actually raise."""
    names = getattr(getattr(request.app.state, "detector", None), "class_names", None)
    if not isinstance(names, dict | list):
        return None
    return supported_negative_rules(names)


def _rule_for(alert_type: str) -> str | None:
    for key, config in PPE_CLASSES.items():
        if config["negative"] == alert_type:
            return key
    return None


@router.get("", response_model=AlertSoundSettings)
async def read_alert_sounds(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The whole matrix, resolved server-side: one source of truth for the UI.

    Every camera gets its effective choice per alert type, so the live player
    never re-implements the override order in the browser.
    """
    sites = await _visible_sites(db, user)
    cameras = await _visible_cameras(db, user)
    rows = await _overrides(db, user)
    overrides = [_override(row) for row in rows]
    catalogue = alert_type_catalogue()
    supported = _supported_rules(request)
    for item in catalogue:
        rule = _rule_for(item["key"])
        item["supported"] = None if supported is None or rule is None else rule in supported
    alert_types = [item["key"] for item in catalogue]

    def matrix(**target: int | None) -> dict[str, EffectiveSound]:
        return {
            alert_type: EffectiveSound(
                **resolve_alert_sound(alert_type, overrides=overrides, **target).__dict__
            )
            for alert_type in alert_types
        }

    return AlertSoundSettings(
        sounds=[dict(item) for item in sound_catalogue()],
        alert_types=catalogue,
        overrides=[_entry(row) for row in rows],
        defaults=matrix(),
        sites={site.id: matrix(site_id=site.id) for site in sites},
        cameras={
            camera.id: matrix(camera_id=camera.id, site_id=camera.site_id) for camera in cameras
        },
    )


@router.get("/resolve", response_model=EffectiveSound)
async def resolve_one(
    alert_type: str = Query(...),
    camera_id: int | None = Query(None, gt=0),
    site_id: int | None = Query(None, gt=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """What this camera (or this site, or the tenant) will actually play."""
    try:
        validate_alert_type(alert_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Unsupported alert type") from exc
    if camera_id is not None:
        camera = await db.get(Camera, camera_id)
        if camera is None or (user.site_id is not None and camera.site_id != user.site_id):
            raise HTTPException(status_code=404, detail="Camera not found")
        site_id = camera.site_id
    elif site_id is not None and user.site_id is not None and site_id != user.site_id:
        raise HTTPException(status_code=404, detail="Site not found")
    rows = await _overrides(db, user)
    choice = resolve_alert_sound(
        alert_type,
        camera_id=camera_id,
        site_id=site_id,
        overrides=[_override(row) for row in rows],
    )
    return EffectiveSound(**choice.__dict__)


async def _checked_target(
    db: AsyncSession,
    user: User,
    scope: str,
    site_id: int | None,
    camera_id: int | None,
) -> tuple[int | None, int | None]:
    """Validate the write target and return the (site_id, camera_id) it names."""
    if scope == "default":
        if user.site_id is not None:
            raise HTTPException(
                status_code=403, detail="A site-scoped account cannot change the tenant default"
            )
        # The tenant default is the sound every site starts from: an installation decision,
        # not a shift decision, so it belongs to the administrator alone.
        if normalise_role(user.role) != PLATFORM_ADMIN:
            raise HTTPException(
                status_code=403, detail="Only an administrator can change the tenant default"
            )
        return None, None
    if scope == "site":
        site = await db.get(Site, site_id)
        if site is None or (user.site_id is not None and site.id != user.site_id):
            raise HTTPException(status_code=404, detail="Site not found")
        return site.id, None
    camera = await db.get(Camera, camera_id)
    if camera is None or (user.site_id is not None and camera.site_id != user.site_id):
        raise HTTPException(status_code=404, detail="Camera not found")
    # A camera override names its camera only; its site is read from the camera,
    # so a camera moved to another site cannot drag a stale site id with it.
    return None, camera.id


@router.put("", response_model=AlertSoundEntry)
async def upsert_alert_sound(
    body: AlertSoundUpsert,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability(MANAGE_ALERT_SOUNDS)),
):
    # Silencing an alert type is not tuning it: a supervisor may pick a different sound for a
    # site or a camera, but only an administrator can switch an alert off, because an alert
    # that nobody hears is the failure this product exists to prevent.
    # Compared through the catalogue, not against a literal: the column stores catalogue names,
    # so a platform administrator could never silence anything while the old name was checked.
    if not body.enabled and normalise_role(user.role) != PLATFORM_ADMIN:
        raise HTTPException(
            status_code=403, detail="Only an administrator can silence an alert type"
        )
    try:
        validate_alert_type(body.alert_type)
        validate_sound(body.sound)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    site_id, camera_id = await _checked_target(db, user, body.scope, body.site_id, body.camera_id)

    query = select(AlertSoundSetting).where(
        AlertSoundSetting.scope == body.scope,
        AlertSoundSetting.alert_type == body.alert_type,
    )
    query = query.where(
        AlertSoundSetting.site_id.is_(None)
        if site_id is None
        else AlertSoundSetting.site_id == site_id
    )
    query = query.where(
        AlertSoundSetting.camera_id.is_(None)
        if camera_id is None
        else AlertSoundSetting.camera_id == camera_id
    )
    row = (await db.execute(query)).scalars().first()
    if row is None:
        row = AlertSoundSetting(
            scope=body.scope,
            site_id=site_id,
            camera_id=camera_id,
            alert_type=body.alert_type,
        )
        db.add(row)
    row.sound = body.sound
    row.enabled = body.enabled
    row.updated_by_user_id = user.id
    await add_audit_event(
        db,
        "alert_sound.updated",
        actor_user_id=user.id,
        target_type=f"alert_sound.{body.scope}",
        target_id=camera_id or site_id or body.alert_type,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={
            "scope": body.scope,
            "site_id": site_id,
            "camera_id": camera_id,
            "alert_type": body.alert_type,
            "sound": body.sound,
            "enabled": body.enabled,
        },
    )
    await db.commit()
    await db.refresh(row)
    return _entry(row)


@router.delete("", status_code=204)
async def clear_alert_sound(
    request: Request,
    scope: str = Query(...),
    alert_type: str = Query(...),
    site_id: int | None = Query(None, gt=0),
    camera_id: int | None = Query(None, gt=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability(MANAGE_ALERT_SOUNDS)),
):
    """Drop one override so the next scope up applies again."""
    if scope not in ("default", "site", "camera"):
        raise HTTPException(status_code=422, detail="Unsupported scope")
    if (
        (scope == "default" and (site_id is not None or camera_id is not None))
        or (scope == "site" and (site_id is None or camera_id is not None))
        or (scope == "camera" and (camera_id is None or site_id is not None))
    ):
        raise HTTPException(status_code=422, detail="The target does not match the scope")
    try:
        validate_alert_type(alert_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Unsupported alert type") from exc
    resolved_site, resolved_camera = await _checked_target(db, user, scope, site_id, camera_id)
    condition = [
        AlertSoundSetting.scope == scope,
        AlertSoundSetting.alert_type == alert_type,
        AlertSoundSetting.site_id.is_(None)
        if resolved_site is None
        else AlertSoundSetting.site_id == resolved_site,
        AlertSoundSetting.camera_id.is_(None)
        if resolved_camera is None
        else AlertSoundSetting.camera_id == resolved_camera,
    ]
    result = await db.execute(delete(AlertSoundSetting).where(*condition))
    if not result.rowcount:
        await db.rollback()
        raise HTTPException(status_code=404, detail="No override at this scope")
    await add_audit_event(
        db,
        "alert_sound.cleared",
        actor_user_id=user.id,
        target_type=f"alert_sound.{scope}",
        target_id=resolved_camera or resolved_site or alert_type,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={
            "scope": scope,
            "site_id": resolved_site,
            "camera_id": resolved_camera,
            "alert_type": alert_type,
        },
    )
    await db.commit()
    return Response(status_code=204)
