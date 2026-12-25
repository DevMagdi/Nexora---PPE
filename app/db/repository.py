from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select

from app.core.auth import hash_password
from app.core.logging import get_logger
from app.core.roles import PLATFORM_ADMIN
from app.core.violation_checker import ViolationEvent

logger = get_logger(__name__)


async def save_violation(
    violation: ViolationEvent, *, alert_channels: Sequence[str] = ()
) -> int | None:
    """Record the violation, and the alerts it owes, in one transaction.

    The alert rows are written here rather than after the fact so that the two cannot come
    apart: a stored violation whose alert was never written is a person who was never told,
    and an alert for a violation that was not stored is a message about nothing.
    """
    try:
        from app.alerts.outbox import write_outbox_rows
        from app.db.models import Violation
        from app.db.session import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            db_violation = Violation(
                camera_id=violation.camera_id,
                violation_type=violation.violation_type,
                zone=getattr(violation, "zone", None),
                confidence=violation.confidence,
                frame_path=violation.frame_path,
            )
            session.add(db_violation)
            await session.flush()
            await write_outbox_rows(session, db_violation.id, alert_channels)
            await session.commit()
            await session.refresh(db_violation)
            return db_violation.id
    except Exception as exc:
        logger.error("Failed to save violation to DB: %s", exc)
        return None


_LABEL_TTL_SECONDS = 60.0
_label_cache: dict[int, tuple[float, str, str | None]] = {}


async def camera_label(camera_id: int) -> tuple[str, str | None]:
    """Camera name and site name for a human-facing message.

    Cached briefly: an alert is rare and deduplicated, but a renamed camera must not
    keep announcing its old name for the rest of the shift.
    """
    import time as _time

    cached = _label_cache.get(camera_id)
    now = _time.monotonic()
    if cached and now - cached[0] < _LABEL_TTL_SECONDS:
        return cached[1], cached[2]
    name, site_name = f"كاميرا {camera_id}", None
    try:
        from app.db.models import Camera, Site
        from app.db.session import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            camera = await session.get(Camera, camera_id)
            if camera is not None:
                name = camera.name
                if camera.site_id:
                    site = await session.get(Site, camera.site_id)
                    site_name = site.name if site is not None else None
    except Exception as exc:
        logger.warning("Could not read camera label (%s)", type(exc).__name__)
    _label_cache[camera_id] = (now, name, site_name)
    return name, site_name


def forget_camera_label(camera_id: int) -> None:
    _label_cache.pop(camera_id, None)


async def record_health_event(
    camera_id: int,
    kind: str,
    severity: str,
    message: str,
    details: dict | None = None,
) -> int | None:
    """Write one camera-health event. Returns its id, or None if it could not be stored."""
    try:
        from app.db.models import CameraHealthEvent
        from app.db.session import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            row = CameraHealthEvent(
                camera_id=camera_id,
                kind=kind,
                severity=severity,
                message=message[:500],
                details=details or None,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return row.id
    except Exception as exc:
        logger.error("Failed to record camera health event (%s)", type(exc).__name__)
        return None


async def record_alert_log(
    violation_id: int | None,
    handler_type: str,
    success: bool,
    error_msg: str | None = None,
    error_detail: str | None = None,
) -> None:
    try:
        from app.db.models import AlertLog
        from app.db.session import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            log = AlertLog(
                violation_id=violation_id,
                handler_type=handler_type,
                success=success,
                error_msg=(error_msg[:1000] if error_msg else None),
                error_detail=(error_detail[:1000] if error_detail else None),
            )
            session.add(log)
            await session.commit()
    except Exception as exc:
        logger.error("Failed to record alert log (%s): %s", handler_type, exc)


async def get_user_by_username(username: str):
    from app.db.models import User
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        q = select(User).where(User.username == username)
        res = await session.execute(q)
        return res.scalar_one_or_none()


async def ensure_bootstrap_user(username: str, password: str) -> None:
    """ينشئ user واحد عند أول تشغيل لو جدول users فاضي."""
    from app.db.models import User
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        res = await session.execute(select(User).limit(1))
        any_user = res.scalar_one_or_none()
        if any_user:
            return

        # The catalogue's own name, not the legacy alias: "admin" is no longer a role the
        # CHECK constraint accepts, so a fresh installation could not create its first
        # administrator at all. Provisioning an administrator is the CLI's job, and this is
        # the CLI path.
        u = User(
            username=username,
            password_hash=hash_password(password),
            role=PLATFORM_ADMIN,
            is_active=True,
            must_change_password=True,
        )
        session.add(u)
        await session.commit()
        logger.warning(
            "Bootstrap industrial admin created: username=%s (CHANGE PASSWORD!)",
            username,
        )
