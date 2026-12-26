from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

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


def _lost_the_bootstrap_insert(exc: IntegrityError) -> bool:
    """True when this integrity error is the bootstrap username already being taken.

    A unique violation is sqlstate 23505. Anything else - a check constraint, a foreign key,
    a column that is not there - is a broken installation and must not be read as "another
    starter got there first", which would leave a site running with no administrator and no
    error to explain it.
    """
    original = getattr(exc, "orig", None)
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    if sqlstate is not None and sqlstate != "23505":
        return False
    constraint = getattr(original, "constraint_name", None)
    if constraint:
        return constraint == "ix_users_username"
    # Drivers that do not expose the constraint (SQLite) name the column instead.
    message = str(original or exc)
    return "ix_users_username" in message or "users.username" in message


async def ensure_bootstrap_user(username: str, password: str) -> None:
    """ينشئ user واحد عند أول تشغيل لو جدول users فاضي."""
    from app.db.models import User
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        # The installation has users, so this is not a first start and no account is minted:
        # changing BOOTSTRAP_USERNAME on a live site must not create a second administrator.
        # It says so instead of returning silently, because a starter configured with a name
        # the database does not hold would otherwise come up with no account it knows and
        # nothing in the log to explain it.
        if await session.scalar(select(User.id).limit(1)):
            # A restart of a populated installation is the normal case and says nothing; the
            # case worth a warning is a starter configured with a name the database does not
            # hold, which would otherwise come up with no account it knows and nothing in the
            # log. Warning on every restart is how an operator learns to skip the warning.
            if await session.scalar(select(User.id).where(User.username == username)) is None:
                logger.warning(
                    "Bootstrap check skipped: this installation already has users, so %s was "
                    "not created. Provision accounts through the API; changing "
                    "BOOTSTRAP_USERNAME does not add an administrator to a site that already "
                    "has one.",
                    username,
                )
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
        try:
            await session.commit()
        except IntegrityError as exc:
            # Two starters read an empty table at the same moment - a rolling restart does
            # exactly that - and this one lost the insert to the other. Only that failure is
            # convergence: any other integrity error is the installation's problem and stays
            # loud, even when some other starter happened to populate the table meanwhile.
            if not _lost_the_bootstrap_insert(exc):
                raise
            await session.rollback()
            # The row this starter was about to write, by name. "Does any user exist" would
            # count a starter configured with a different BOOTSTRAP_USERNAME as its own.
            if not await session.scalar(select(User.id).where(User.username == username)):
                raise
            logger.info(
                "Bootstrap administrator already created by another starter: username=%s",
                username,
            )
            return
        logger.warning(
            "Bootstrap industrial admin created: username=%s (CHANGE PASSWORD!)",
            username,
        )


# One row for the installation's shared model: the counters are not per camera.
INFERENCE_COUNTER_ROW_ID = 1


async def load_inference_counters() -> dict:
    """What the last run counted, and whether this process is allowed to write over it.

    ``loaded`` is the point of the answer. "There is no row yet" and "the row could not be
    read" both look like zeros, and a process that starts during a database outage would
    then flush its own zero over a stored total five seconds later - destroying the exact
    number this table exists to keep, with a counted_since date that makes it look real.
    A caller that sees ``loaded: False`` must not save at all.
    """
    from app.db.models import InferenceCounter
    from app.db.session import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as session:
            row = await session.get(InferenceCounter, INFERENCE_COUNTER_ROW_ID)
    except Exception as exc:
        logger.warning(
            "Could not read the inference counters (%s); they will not be written over",
            type(exc).__name__,
        )
        return {"completed": 0, "dropped": 0, "counted_since": None, "loaded": False}
    if row is None:
        return {"completed": 0, "dropped": 0, "counted_since": None, "loaded": True}
    return {
        "completed": int(row.completed or 0),
        "dropped": int(row.dropped or 0),
        "counted_since": row.counted_since,
        "loaded": True,
    }


async def save_inference_counters(
    completed: int, dropped: int, counted_since: datetime | None = None
) -> datetime | None:
    """Write the counters down, and say when counting began.

    Never raises: counting must not be able to stop a frame. The period comes back so the
    caller can report it without reading the row again.
    """
    from app.db.models import InferenceCounter
    from app.db.session import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as session:
            row = await session.get(InferenceCounter, INFERENCE_COUNTER_ROW_ID)
            if row is None:
                row = InferenceCounter(
                    id=INFERENCE_COUNTER_ROW_ID,
                    completed=int(completed),
                    dropped=int(dropped),
                    counted_since=counted_since or datetime.now(UTC).replace(tzinfo=None),
                )
                session.add(row)
            else:
                row.completed = int(completed)
                row.dropped = int(dropped)
            await session.commit()
            return row.counted_since
    except Exception as exc:
        logger.warning("Could not store the inference counters (%s)", type(exc).__name__)
        return None
