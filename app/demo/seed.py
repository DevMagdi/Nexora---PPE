"""Apply the demo dataset to a database, or take it away again.

**This is a fresh installation's seed, not a repair tool for a live one.** It writes its own
sites and its own accounts; on an installation whose demonstration was built another way - the
hosted demo is, with different site names and a portfolio key of its own - running it replaces
that dataset with this one. Fix the live installation in the console; use this for the fresh
install that has to be reproducible.

**Its account zones are only meaningful on a database it created.** A zone-confined account's
zone is read from the plan's own cameras (`account_zone`), so the name is correct exactly when
the cameras in front of it are the ones this plan drew. On the hosted demo they were not: the
accounts carried «خط التعبئة» while the site's only camera carried «منطقة التحميل» and
«منطقة محظورة», and every check passed because both names were spelled plausibly. That is why
`assert_account_zones_exist` reads the database before the accounts are written: a plan and a
database that disagree are a refusal, not a silent empty queue.

Three rules shape this module.

**It refuses rather than guesses.** The seed writes sites, cameras, zones, violations, health
events and alert logs. If the database already holds a site, a camera, a violation or a
health event that this seed did not create, it stops before writing anything and says what it
found. A demo that quietly landed inside a customer's installation would be the worst thing
this repository could ship, so the check runs first and there is no override for it.

**It replaces its own rows, never duplicates them.** Running it twice leaves one dataset, not
two: the previous demo rows are removed by the marker this seed puts on every name it writes,
then the new ones are inserted. With a pinned anchor the second run produces the same values
as the first.

Accounts: the demo logins are written only when `DEMO_ACCOUNT_PASSWORD` is set, and only the
`demo-` ones. Any other account - the bootstrap administrator, an operator's own - is left
alone, and the seed never deletes one it did not name.
"""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select

from app.core.auth import hash_password
from app.core.config import settings
from app.db.audit import add_audit_event
from app.db.models import (
    AlertLog,
    AuditLog,
    Camera,
    CameraHealthEvent,
    CameraZone,
    Site,
    User,
    Violation,
)
from app.db.secret_box import encrypt_text
from app.db.session import AsyncSessionLocal
from app.demo.evidence import card_path, render_evidence_card
from app.demo.plan import (
    DEMO_ACCOUNTS,
    DEMO_CAMERA_NAMES,
    DEMO_PORTFOLIO,
    DEMO_SEED_VERSION,
    DEMO_SITE_NAMES,
    DEMO_TENANT,
    EVIDENCE_PREFIX,
    DemoPlan,
    account_zone,
    build_plan,
    current_shift,
)
from app.reports.shift import SHIFTS

DEMO_SEED_ACTION = "demo.seed"
DEMO_PURGE_ACTION = "demo.purged"


class DemoSeedRefused(RuntimeError):
    """The database is not a demo database, and the seed will not touch it."""


@dataclass(frozen=True)
class DemoSeedResult:
    batch: str
    anchor: datetime
    digest: str
    replaced: bool
    sites: int
    cameras: int
    zones: int
    violations: int
    open_violations: int
    health_events: int
    alerts: int  # always 0: this installation has no alert channel, and the console says so
    evidence_files: int
    removed_violations: int
    site_names: tuple[str, ...]
    camera_names: tuple[str, ...]
    shift_key: str
    shift_label: str
    day: date
    accounts: int = 0  # demo logins written; 0 when DEMO_ACCOUNT_PASSWORD is unset


@dataclass(frozen=True)
class DemoPurgeResult:
    sites: int
    cameras: int
    zones: int
    violations: int
    health_events: int
    # Alert rows removed with the violations. The seed writes none, but a demonstration can
    # produce them once a camera is running, and the purge has to take them with the events.
    alerts: int
    evidence_files: int
    site_names: tuple[str, ...]


def batch_id(anchor: datetime) -> str:
    return f"demo-v{DEMO_SEED_VERSION}-{anchor:%Y%m%dT%H%M%S}"


def frames_root(frames_dir: str | Path | None = None) -> Path:
    return Path(frames_dir if frames_dir is not None else settings.FRAMES_DIR)


async def _find_demo_rows(db) -> tuple[list[Site], list[Camera]]:
    sites = list(
        (await db.execute(select(Site).where(Site.name.in_(DEMO_SITE_NAMES)))).scalars().all()
    )
    demo_site_ids = {site.id for site in sites}
    # Ownership is the pair, not the name: a camera carrying a demo name but sitting on a
    # site this seed did not create belongs to somebody else, and is never removed.
    cameras = [
        camera
        for camera in (await db.execute(select(Camera))).scalars().all()
        if camera.name in DEMO_CAMERA_NAMES and camera.site_id in demo_site_ids
    ]
    return sites, cameras


async def _previous_batch_violation_ids(db) -> set[int] | None:
    """The violations the last recorded batch wrote, or None when there is no record.

    A demo camera that somebody pointed at a live stream records real events on it, and those
    rows are not the seed's to delete. The batch record is how the seed tells its own rows from
    a person's, because a demo camera name is not evidence of anything once the camera runs.
    """
    row = (
        await db.execute(
            select(AuditLog)
            .where(AuditLog.action == DEMO_SEED_ACTION)
            .order_by(AuditLog.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None or not isinstance(row.details, dict):
        return None
    recorded = row.details.get("violation_ids")
    if not isinstance(recorded, list):
        return None
    return {int(value) for value in recorded if isinstance(value, int)}


async def _refuse_if_tenant_data(db) -> None:
    """Stop before writing when anything in this database is not the demo's own."""
    _demo_sites, demo_cameras = await _find_demo_rows(db)
    demo_camera_ids = {camera.id for camera in demo_cameras}

    foreign_sites = [
        site.name
        for site in (await db.execute(select(Site))).scalars().all()
        if site.name not in DEMO_SITE_NAMES
    ]
    foreign_cameras = [
        camera.name
        for camera in (await db.execute(select(Camera))).scalars().all()
        if camera.id not in demo_camera_ids
    ]
    foreign_violations = (
        (
            await db.execute(
                select(Violation.id).where(Violation.camera_id.notin_(demo_camera_ids)).limit(5)
            )
        )
        .scalars()
        .all()
    )
    foreign_health = (
        (
            await db.execute(
                select(CameraHealthEvent.id)
                .where(CameraHealthEvent.camera_id.notin_(demo_camera_ids))
                .limit(5)
            )
        )
        .scalars()
        .all()
    )

    # A violation on one of the demo's own cameras is still not the seed's when the last batch
    # does not record writing it: somebody pointed a demo camera at a live stream during a
    # visit, and that row is a real event. The camera's name proves nothing once it runs.
    if demo_camera_ids:
        written = await _previous_batch_violation_ids(db)
        on_demo_cameras = (
            (await db.execute(select(Violation.id).where(Violation.camera_id.in_(demo_camera_ids))))
            .scalars()
            .all()
        )
        foreign_violations = list(foreign_violations) + [
            violation_id
            for violation_id in on_demo_cameras
            if written is None or violation_id not in written
        ]

    findings: list[str] = []
    if foreign_sites:
        findings.append("site: " + ", ".join(foreign_sites[:3]))
    if foreign_cameras:
        findings.append("camera: " + ", ".join(foreign_cameras[:3]))
    if foreign_violations:
        findings.append(f"{len(foreign_violations)} violation(s) this seed did not write")
    if foreign_health:
        findings.append(f"{len(foreign_health)} camera-health event(s) on other cameras")
    if findings:
        raise DemoSeedRefused(
            "Refused: this database already holds data the demo seed did not create ("
            + "; ".join(findings)
            + "). The demo seed only writes into a database with no tenant records of its own. "
            "Point it at a fresh installation, or give the demo its own database."
        )


DEMO_ACCOUNT_PREFIX = "demo-"
# The password is never written into the repository. The seed takes it from the environment,
# and refuses to invent one: a demo login with a committed default password is a real
# credential on a host that may be reachable.
DEMO_PASSWORD_ENV = "DEMO_ACCOUNT_PASSWORD"
DEMO_TOTP_ENV = "DEMO_ACCOUNT_TOTP_SECRET"


async def assert_account_zones_exist(db, plan: DemoPlan) -> None:
    """Refuse when a zone an account would be confined to is not a zone a camera carries.

    The API refuses such an account and the queue it produces is empty, so a seed that wrote one
    would leave a demonstration that looks like "nothing to do". The names are read from the
    database here, not from the plan that wrote the accounts, which is the whole point: a plan
    whose cameras were edited, or a database whose cameras were drawn by something else, has to
    stop the run rather than produce an account nobody can explain.
    """
    rows = (
        await db.execute(
            select(Camera.site_id, CameraZone.name).join(
                CameraZone, CameraZone.camera_id == Camera.id
            )
        )
    ).all()
    carried: dict[int | None, set[str]] = {}
    for site_id, name in rows:
        carried.setdefault(site_id, set()).add(name)

    for definition in DEMO_ACCOUNTS:
        zone = account_zone(definition)
        if zone is None:
            continue
        site_id = None
        if definition.site_index is not None:
            site_id = (
                await db.execute(
                    select(Site.id).where(Site.name == plan.sites[definition.site_index].name)
                )
            ).scalar_one()
        known = sorted(carried.get(site_id, set()))
        if zone in known:
            continue
        raise DemoSeedRefused(
            f"Refused: {definition.username} would be confined to zone {zone!r}, which no camera "
            f"on its site carries. This site's cameras carry: "
            f"{', '.join(known) if known else '(no zones)'}. The plan and the database disagree; "
            "fix the plan's camera zones or the installation's accounts before seeding."
        )


async def _seed_accounts(db, plan: DemoPlan) -> int:
    """Write or correct the demo logins, one per username. Running twice changes nothing twice."""
    password = os.environ.get(DEMO_PASSWORD_ENV)
    totp_secret = os.environ.get(DEMO_TOTP_ENV)
    if not password:
        # Coherent demo, no logins: the data is what the tests and the console need. The
        # accounts are opt-in because they need a password that is not in this file.
        return 0

    await assert_account_zones_exist(db, plan)

    written = 0
    for definition in DEMO_ACCOUNTS:
        zone = account_zone(definition)
        site_id = None
        if definition.site_index is not None:
            site = (
                await db.execute(
                    select(Site).where(Site.name == plan.sites[definition.site_index].name)
                )
            ).scalar_one()
            site_id = site.id
        expires_at = None
        if definition.access_days is not None:
            # Counted from the seed's own anchor, so the same anchor produces the same dates and
            # a contractor account is never seeded without the end date its role requires.
            expires_at = plan.anchor + timedelta(days=definition.access_days)
        wanted = {
            "role": definition.role,
            "site_id": site_id,
            "zone": zone,
            "portfolio": definition.portfolio,
            "is_active": True,
            # A demo login that demands a password change on first use is a demo nobody can
            # walk through. The account is a demonstration, and the password is not reused.
            "must_change_password": False,
            "access_expires_at": expires_at,
        }
        user = (
            await db.execute(select(User).where(User.username == definition.username))
        ).scalar_one_or_none()
        if user is None:
            user = User(username=definition.username, password_hash=hash_password(password))
            db.add(user)
            for field, value in wanted.items():
                setattr(user, field, value)
        else:
            # Correct, do not duplicate: an existing demo account whose zone was cleared by
            # hand or whose role drifted is put back to what the plan says.
            for field, value in wanted.items():
                setattr(user, field, value)
            # A locked-out demo account is a broken demo. The seed clears the lock, and only
            # the lock: the password the operator set is left alone.
            user.failed_login_attempts = 0
            user.locked_until = None
        if totp_secret:
            # One secret for the demonstration accounts, from the environment, so a fresh
            # installation can be signed into with the codes in the vault instead of somebody
            # enrolling seven authenticators by hand.
            user.totp_secret_enc = encrypt_text(totp_secret)
            user.totp_confirmed_at = plan.anchor
            user.totp_last_counter = None
        written += 1
    await db.flush()
    return written


async def _delete_demo_rows(db, frames: Path) -> tuple[int, int, int, int, int, int]:
    """Remove the previous demo dataset, returning what was removed."""
    sites, cameras = await _find_demo_rows(db)
    camera_ids = [camera.id for camera in cameras]
    site_ids = [site.id for site in sites]
    removed_files = 0
    removed_violations = 0
    removed_health = 0
    removed_zones = 0
    removed_alerts = 0
    # The demo logins go with the demo data - but only when this run is about to write them
    # back. A run without DEMO_ACCOUNT_PASSWORD used to delete twelve accounts and replace them
    # with nothing, which turns "seed the data" into "wipe the logins" for anybody who forgot the
    # variable. Delete when writing, leave alone when not.
    if os.environ.get(DEMO_PASSWORD_ENV):
        await db.execute(delete(User).where(User.username.startswith(DEMO_ACCOUNT_PREFIX)))

    if camera_ids:
        frames_rows = (
            await db.execute(
                select(Violation.id, Violation.frame_path).where(
                    Violation.camera_id.in_(camera_ids)
                )
            )
        ).all()
        violation_ids = [row[0] for row in frames_rows]
        if violation_ids:
            alerts = await db.execute(
                delete(AlertLog).where(AlertLog.violation_id.in_(violation_ids))
            )
            removed_alerts = alerts.rowcount or 0
            deleted = await db.execute(delete(Violation).where(Violation.id.in_(violation_ids)))
            removed_violations = deleted.rowcount or 0
        for _id, frame_path in frames_rows:
            # Only the seed's own cards. A real frame on a demo camera was written by the
            # camera worker with a different name, and it is not this seed's to delete.
            if (
                frame_path
                and Path(frame_path).name.startswith(EVIDENCE_PREFIX)
                and _remove_file(frames / frame_path)
            ):
                removed_files += 1
        zones = await db.execute(delete(CameraZone).where(CameraZone.camera_id.in_(camera_ids)))
        removed_zones = zones.rowcount or 0
        health = await db.execute(
            delete(CameraHealthEvent).where(CameraHealthEvent.camera_id.in_(camera_ids))
        )
        removed_health = health.rowcount or 0
        await db.execute(delete(Camera).where(Camera.id.in_(camera_ids)))
        for camera_id in camera_ids:
            _remove_empty_dir(frames / f"camera_{camera_id}")
    if site_ids:
        await db.execute(delete(Site).where(Site.id.in_(site_ids)))
    # Cards left behind under an id this run no longer uses: ids are reused on SQLite and not
    # on PostgreSQL, so a previous batch's directory can belong to nobody. The `demo_` prefix
    # is this seed's own namespace, and the camera worker never writes it.
    removed_files += _sweep_demo_cards(frames)
    await db.flush()
    return (
        removed_violations,
        removed_zones,
        removed_health,
        removed_alerts,
        removed_files,
        len(site_ids),
    )


def _remove_file(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except OSError:
        return False


def _remove_empty_dir(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.rmdir()


def _sweep_demo_cards(frames: Path) -> int:
    if not frames.is_dir():
        return 0
    removed = 0
    for path in frames.glob(f"camera_*/{EVIDENCE_PREFIX}*.jpg"):
        if _remove_file(path):
            removed += 1
    for directory in frames.glob("camera_*"):
        _remove_empty_dir(directory)
    return removed


def _write_card(frames: Path, relative: str, payload: bytes) -> Path:
    target = frames / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    return target


async def seed_demo(
    *,
    anchor: datetime | None = None,
    session_factory=None,
    frames_dir: str | Path | None = None,
    app_env: str | None = None,
    allow_production: bool = False,
) -> DemoSeedResult:
    """Write the demo dataset. Raises DemoSeedRefused instead of writing into real data."""
    environment = app_env if app_env is not None else settings.APP_ENV
    if environment == "prod" and not allow_production:
        raise DemoSeedRefused(
            "Refused: APP_ENV is prod. Demo data does not belong on a production installation; "
            "pass --allow-production only on a staging or demonstration host that is labelled "
            "as such."
        )

    plan: DemoPlan = build_plan(anchor)
    factory = session_factory or AsyncSessionLocal
    frames = frames_root(frames_dir)
    written: list[Path] = []

    async with factory() as db:
        await _refuse_if_tenant_data(db)
        removed = await _delete_demo_rows(db, frames)
        replaced = removed[0] > 0 or removed[5] > 0

        try:
            sites: list[Site] = []
            for definition in plan.sites:
                site = Site(
                    name=definition.name,
                    kind=definition.kind,
                    location=definition.location,
                    # Both plants sit under one portfolio key, which is what makes a portfolio
                    # owner's screen different from a site administrator's. One site in a
                    # portfolio demonstrates nothing.
                    portfolio=DEMO_PORTFOLIO,
                )
                db.add(site)
                sites.append(site)
            await db.flush()

            suspended_index = plan.suspended_camera_index
            suspended_at = plan.suspension_time()
            cameras: list[Camera] = []
            for position, definition in enumerate(plan.cameras):
                camera = Camera(
                    name=definition.name,
                    source_type="rtsp",
                    source_uri=definition.source_uri,
                    site_id=sites[definition.site_index].id,
                    enabled_classes=list(definition.rules),
                    # Truthful, not decorative: a camera that is on is launched at boot, and
                    # these four have no stream behind them until an operator points one at a
                    # real camera. Off is the state that says so.
                    is_active=False,
                    # A camera whose angle changed and was never confirmed is marked stale, and
                    # its counting stopped: the health feed and the violation rows have to agree.
                    zones_stale_at=(suspended_at if position == suspended_index else None),
                )
                db.add(camera)
                cameras.append(camera)
            await db.flush()

            zones = 0
            for definition, camera in zip(plan.cameras, cameras, strict=True):
                for zone_definition in definition.zones:
                    db.add(
                        CameraZone(
                            camera_id=camera.id,
                            name=zone_definition.name,
                            kind=zone_definition.kind,
                            polygon=[list(point) for point in zone_definition.polygon],
                            is_enabled=True,
                        )
                    )
                    zones += 1

            accounts = await _seed_accounts(db, plan)

            violations: list[Violation] = []
            evidence_files = 0
            sequence = 0
            for row in plan.violations:
                camera = cameras[row.camera_index]
                frame_path = None
                if row.evidence:
                    sequence += 1
                    frame_path = card_path(camera.id, sequence)
                    # The camera's position in the dataset, not its database id: the id is
                    # reused on SQLite and not on PostgreSQL, and a card that said "camera 5"
                    # after a re-run would break the one promise a pinned anchor makes.
                    payload = render_evidence_card(
                        camera_label=f"camera {row.camera_index + 1}",
                        rule=row.rule,
                        occurred_at=row.occurred_at,
                        seed_version=DEMO_SEED_VERSION,
                    )
                    written.append(_write_card(frames, frame_path, payload))
                    evidence_files += 1
                violation = Violation(
                    camera_id=camera.id,
                    violation_type=row.rule,
                    zone=row.zone,
                    confidence=row.confidence,
                    timestamp=row.occurred_at,
                    frame_path=frame_path,
                    resolved_at=row.resolved_at,
                )
                db.add(violation)
                violations.append(violation)
            await db.flush()

            # A resolved violation carries the audit row the console writes when a person
            # closes one. Without it the row says it was resolved and nothing says by whom or
            # when, which is exactly the gap an inspector asks about.
            camera_sites = {camera.id: camera.site_id for camera in cameras}
            for planned, violation in zip(plan.violations, violations, strict=True):
                if planned.resolved_at is None:
                    continue
                # Sealed through the one writer, so a fresh demo install verifies: inserting
                # AuditLog rows directly left 61 of 313 rows without a seal and made
                # scripts/verify_audit_chain.py report BROKEN on data the product had just
                # written itself.
                await add_audit_event(
                    db,
                    "violation.resolved",
                    target_type="violation",
                    target_id=violation.id,
                    details={"source": "demo_seed", "demo": True},
                    site_id=camera_sites.get(violation.camera_id),
                    created_at=planned.resolved_at,
                )

            for event in plan.health_events:
                db.add(
                    CameraHealthEvent(
                        camera_id=cameras[event.camera_index].id,
                        kind=event.kind,
                        severity=event.severity,
                        message=event.message,
                        details=event.details,
                        created_at=event.created_at,
                        acknowledged_at=event.created_at if event.acknowledged else None,
                    )
                )
            # No alert rows, on purpose. This installation has no channel configured, and the
            # console says so in a banner on the first screen. Seeding "delivered" rows beside
            # that banner would be the product claiming a delivery it cannot make.

            batch = batch_id(plan.anchor)
            await add_audit_event(
                db,
                DEMO_SEED_ACTION,
                target_type="demo_seed",
                target_id=batch,
                details={
                    "version": DEMO_SEED_VERSION,
                    # The invented identity the screens show, kept here as well so whoever
                    # audits this database can see it was invented and when it was written.
                    "tenant": {**DEMO_TENANT, "demo": True},
                    "anchor": plan.anchor.isoformat(),
                    "digest": plan.digest(),
                    "sites": list(plan.site_names),
                    "cameras": [camera.name for camera in plan.cameras],
                    "counts": {
                        "sites": len(plan.sites),
                        "cameras": len(plan.cameras),
                        "zones": zones,
                        "violations": len(plan.violations),
                        "health_events": len(plan.health_events),
                        "evidence_files": evidence_files,
                    },
                    "violation_ids": [violation.id for violation in violations],
                    "replaced_previous_batch": replaced,
                },
            )
            await db.commit()
        except Exception:
            await db.rollback()
            for path in written:
                _remove_file(path)
            raise

    shift_key, day = current_shift(plan.anchor)
    return DemoSeedResult(
        batch=batch_id(plan.anchor),
        anchor=plan.anchor,
        digest=plan.digest(),
        replaced=replaced,
        sites=len(plan.sites),
        cameras=len(plan.cameras),
        zones=zones,
        violations=len(plan.violations),
        open_violations=plan.open_violations,
        health_events=len(plan.health_events),
        alerts=0,
        evidence_files=evidence_files,
        removed_violations=removed[0],
        site_names=plan.site_names,
        camera_names=tuple(camera.name for camera in plan.cameras),
        shift_key=shift_key,
        shift_label=SHIFTS[shift_key].label,
        accounts=accounts,
        day=day,
    )


async def purge_demo(
    *,
    session_factory=None,
    frames_dir: str | Path | None = None,
) -> DemoPurgeResult:
    """Remove every demo row and every evidence card this seed wrote. Leaves the rest alone."""
    factory = session_factory or AsyncSessionLocal
    frames = frames_root(frames_dir)
    async with factory() as db:
        sites, cameras = await _find_demo_rows(db)
        camera_ids = [camera.id for camera in cameras]
        violation_ids: list[int] = []
        if camera_ids:
            violation_ids = list(
                (await db.execute(select(Violation.id).where(Violation.camera_id.in_(camera_ids))))
                .scalars()
                .all()
            )
        removed = await _delete_demo_rows(db, frames)
        if removed[0] or removed[5]:
            await add_audit_event(
                db,
                DEMO_PURGE_ACTION,
                target_type="demo_seed",
                details={
                    "version": DEMO_SEED_VERSION,
                    # The invented identity the screens show, kept here as well so whoever
                    # audits this database can see it was invented and when it was written.
                    "tenant": {**DEMO_TENANT, "demo": True},
                    "sites": [site.name for site in sites],
                    "violations": removed[0],
                    "evidence_files": removed[4],
                },
            )
        await db.commit()
    return DemoPurgeResult(
        sites=removed[5],
        cameras=len(camera_ids),
        zones=removed[1],
        violations=len(violation_ids),
        health_events=removed[2],
        alerts=removed[3],
        evidence_files=removed[4],
        site_names=tuple(site.name for site in sites),
    )


__all__ = [
    "DEMO_PURGE_ACTION",
    "DEMO_SEED_ACTION",
    "DemoPurgeResult",
    "DemoSeedRefused",
    "DemoSeedResult",
    "batch_id",
    "purge_demo",
    "seed_demo",
]
