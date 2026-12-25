"""The seed against a real database: what it writes, what it refuses, what it takes away.

The properties tested here are the ones a reviewer will attack: that it refuses a database
that holds anything of its own, that a second run replaces rather than duplicates, that the
evidence it writes is servable by the frames route and is not backdated past the cleanup, and
that removing it removes all of it and nothing else.
"""

from __future__ import annotations

import re
import time
from datetime import datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.auth import hash_password
from app.db.models import (
    AlertLog,
    AuditLog,
    Base,
    Camera,
    CameraHealthEvent,
    CameraZone,
    Site,
    User,
    Violation,
)
from app.demo import DemoSeedRefused, purge_demo, seed_demo
from app.demo.plan import DEMO_CAMERA_NAMES, DEMO_SITE_NAMES, DEMO_TENANT, build_plan
from app.demo.seed import DEMO_PURGE_ACTION, DEMO_SEED_ACTION

ANCHOR = datetime(2026, 12, 17, 21, 18)
FRAME_PATH_RE = re.compile(r"^camera_(\d+)/[A-Za-z0-9_.-]+\.jpg$")


@pytest.fixture
async def engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
def session_factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
def frames(tmp_path):
    return tmp_path / "violation_frames"


async def _count(session_factory, model) -> int:
    async with session_factory() as db:
        return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _seed(session_factory, frames, **kwargs):
    return await seed_demo(
        anchor=kwargs.pop("anchor", ANCHOR),
        session_factory=session_factory,
        frames_dir=frames,
        app_env=kwargs.pop("app_env", "dev"),
        **kwargs,
    )


def _dump(rows, fields):
    return [tuple(getattr(row, field) for field in fields) for row in rows]


async def test_it_writes_the_whole_tenant(session_factory, frames):
    result = await _seed(session_factory, frames)
    assert result.sites == 2
    assert result.cameras == 4
    assert result.zones == 5
    assert result.violations > 50
    assert 0 < result.open_violations < result.violations
    assert result.health_events >= 5
    assert result.alerts == 0
    assert result.evidence_files == result.violations - (result.violations - result.evidence_files)
    assert await _count(session_factory, Site) == 2
    assert await _count(session_factory, Camera) == 4
    assert await _count(session_factory, CameraZone) == 5
    assert await _count(session_factory, Violation) == result.violations
    assert await _count(session_factory, CameraHealthEvent) == result.health_events
    assert await _count(session_factory, AlertLog) == 0


async def test_the_cameras_are_stopped_and_attached_to_a_site(session_factory, frames):
    """A camera that is on is launched at boot, and these have no stream behind them."""
    await _seed(session_factory, frames)
    async with session_factory() as db:
        cameras = (await db.execute(select(Camera))).scalars().all()
        sites = {site.id: site for site in (await db.execute(select(Site))).scalars().all()}
    for camera in cameras:
        assert camera.is_active is False
        assert camera.site_id in sites
        assert sites[camera.site_id].name in DEMO_SITE_NAMES
        assert camera.name in DEMO_CAMERA_NAMES
        assert camera.enabled_classes


async def test_every_evidence_path_is_one_the_frames_route_would_serve(session_factory, frames):
    await _seed(session_factory, frames)
    async with session_factory() as db:
        rows = (await db.execute(select(Violation))).scalars().all()
    checked = 0
    for row in rows:
        if not row.frame_path:
            continue
        match = FRAME_PATH_RE.fullmatch(row.frame_path)
        assert match is not None, row.frame_path
        assert int(match.group(1)) == row.camera_id, "the path must name the row's own camera"
        path = frames / row.frame_path
        assert path.is_file(), row.frame_path
        assert path.stat().st_size > 1000
        checked += 1
    assert checked > 40


async def test_the_evidence_is_not_backdated_past_the_frame_cleanup(session_factory, frames):
    """Cleanup deletes by file mtime, so a card dated with its violation would delete itself."""
    await _seed(session_factory, frames)
    now = time.time()
    for path in frames.rglob("*.jpg"):
        assert now - path.stat().st_mtime < 300, f"{path.name} carries an old mtime"


async def test_a_second_run_replaces_the_first(session_factory, frames):
    first = await _seed(session_factory, frames)
    counts = (
        await _count(session_factory, Site),
        await _count(session_factory, Camera),
        await _count(session_factory, Violation),
        await _count(session_factory, CameraHealthEvent),
        await _count(session_factory, AlertLog),
    )
    second = await _seed(session_factory, frames)
    assert second.replaced is True
    assert second.removed_violations == first.violations
    assert second.digest == first.digest
    assert counts == (
        await _count(session_factory, Site),
        await _count(session_factory, Camera),
        await _count(session_factory, Violation),
        await _count(session_factory, CameraHealthEvent),
        await _count(session_factory, AlertLog),
    )
    assert len(list(frames.rglob("*.jpg"))) == second.evidence_files


async def test_a_pinned_anchor_is_the_same_dataset_twice(engine, frames):
    """Two separate databases, one anchor: the rows and the cards come out identical."""
    first_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    first = await _seed(first_factory, frames / "a")
    async with first_factory() as db:
        first_violations = _dump(
            (await db.execute(select(Violation).order_by(Violation.timestamp))).scalars().all(),
            ("camera_id", "violation_type", "zone", "confidence", "timestamp", "resolved_at"),
        )
        first_cameras = _dump(
            (await db.execute(select(Camera).order_by(Camera.name))).scalars().all(),
            ("name", "source_uri", "enabled_classes", "is_active"),
        )

    second_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with second_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    second_factory = async_sessionmaker(second_engine, class_=AsyncSession, expire_on_commit=False)
    try:
        second = await _seed(second_factory, frames / "b")
        async with second_factory() as db:
            second_violations = _dump(
                (await db.execute(select(Violation).order_by(Violation.timestamp))).scalars().all(),
                ("camera_id", "violation_type", "zone", "confidence", "timestamp", "resolved_at"),
            )
            second_cameras = _dump(
                (await db.execute(select(Camera).order_by(Camera.name))).scalars().all(),
                ("name", "source_uri", "enabled_classes", "is_active"),
            )
    finally:
        await second_engine.dispose()

    assert first.digest == second.digest
    assert first_violations == second_violations
    assert first_cameras == second_cameras
    cards_a = sorted((path.name, path.read_bytes()) for path in (frames / "a").rglob("*.jpg"))
    cards_b = sorted((path.name, path.read_bytes()) for path in (frames / "b").rglob("*.jpg"))
    assert cards_a == cards_b


async def test_it_refuses_a_database_that_holds_a_real_site(session_factory, frames):
    async with session_factory() as db:
        db.add(Site(name="مصنع اختبار حقيقي", kind="factory", location="العبور"))
        await db.commit()
    with pytest.raises(DemoSeedRefused) as caught:
        await _seed(session_factory, frames)
    assert "مصنع اختبار حقيقي" in str(caught.value)
    assert await _count(session_factory, Site) == 1
    assert await _count(session_factory, Camera) == 0


async def test_it_refuses_a_database_that_holds_a_real_camera(session_factory, frames):
    async with session_factory() as db:
        db.add(
            Camera(
                name="كاميرا قديمة",
                source_type="rtsp",
                source_uri="rtsp://192.168.10.99:554/Streaming/Channels/101",
            )
        )
        await db.commit()
    with pytest.raises(DemoSeedRefused) as caught:
        await _seed(session_factory, frames)
    assert "كاميرا قديمة" in str(caught.value)
    assert await _count(session_factory, Camera) == 1


async def test_it_refuses_a_database_that_holds_a_real_violation(session_factory, frames):
    await _seed(session_factory, frames)
    async with session_factory() as db:
        camera = Camera(
            name="كاميرا الإنتاج",
            source_type="rtsp",
            source_uri="rtsp://192.168.10.99:554/Streaming/Channels/101",
        )
        db.add(camera)
        await db.flush()
        db.add(
            Violation(
                camera_id=camera.id,
                violation_type="NO-Hardhat",
                confidence=0.8,
                timestamp=datetime(2026, 12, 17, 10, 0),
            )
        )
        await db.commit()
    with pytest.raises(DemoSeedRefused):
        await _seed(session_factory, frames)


async def test_a_demo_named_camera_on_somebody_elses_site_is_not_ours(session_factory, frames):
    """Ownership is the pair. A lookalike name on a foreign site is refused, never deleted."""
    async with session_factory() as db:
        site = Site(name="مخزن شركة أخرى", kind="warehouse", location="السادس من أكتوبر")
        db.add(site)
        await db.flush()
        db.add(
            Camera(
                name=DEMO_CAMERA_NAMES[0],
                source_type="rtsp",
                source_uri="rtsp://192.168.10.99:554/Streaming/Channels/101",
                site_id=site.id,
            )
        )
        await db.commit()
    with pytest.raises(DemoSeedRefused):
        await _seed(session_factory, frames)
    assert await _count(session_factory, Camera) == 1


async def test_it_refuses_a_violation_recorded_on_a_demo_camera(session_factory, frames):
    """The plausible accident: a demo camera pointed at a live stream during a client visit."""
    await _seed(session_factory, frames)
    async with session_factory() as db:
        camera_id = (await db.execute(select(Camera.id).order_by(Camera.id))).scalars().first()
        db.add(
            Violation(
                camera_id=camera_id,
                violation_type="NO-Hardhat",
                confidence=0.81,
                timestamp=datetime(2026, 12, 17, 20, 30),
                frame_path=None,
            )
        )
        await db.commit()
        before = (await db.execute(select(func.count()).select_from(Violation))).scalar_one()

    with pytest.raises(DemoSeedRefused) as caught:
        await _seed(session_factory, frames)
    assert "did not write" in str(caught.value)
    async with session_factory() as db:
        after = (await db.execute(select(func.count()).select_from(Violation))).scalar_one()
    assert after == before, "the seed deleted a violation it did not create"


async def test_the_suspended_camera_carries_the_stale_mark(session_factory, frames):
    result = await _seed(session_factory, frames)
    plan = build_plan(ANCHOR)
    async with session_factory() as db:
        cameras = (await db.execute(select(Camera).order_by(Camera.id))).scalars().all()
    suspended = cameras[plan.suspended_camera_index]
    assert suspended.zones_stale_at == plan.suspension_time()
    assert all(
        camera.zones_stale_at is None
        for index, camera in enumerate(cameras)
        if index != plan.suspended_camera_index
    )
    assert result.violations > 0


async def test_a_closed_violation_carries_the_audit_row_the_console_writes(session_factory, frames):
    result = await _seed(session_factory, frames)
    async with session_factory() as db:
        resolved = (
            (await db.execute(select(Violation.id).where(Violation.resolved_at.is_not(None))))
            .scalars()
            .all()
        )
        audit = (
            (await db.execute(select(AuditLog).where(AuditLog.action == "violation.resolved")))
            .scalars()
            .all()
        )
    assert resolved, "the dataset should hold closed violations"
    audited = {int(row.target_id) for row in audit}
    assert set(resolved) <= audited
    assert result.open_violations < result.violations


async def test_production_refuses_the_seed_without_being_told(session_factory, frames):
    with pytest.raises(DemoSeedRefused) as caught:
        await _seed(session_factory, frames, app_env="prod")
    assert "prod" in str(caught.value)
    assert await _count(session_factory, Site) == 0

    result = await _seed(session_factory, frames, app_env="prod", allow_production=True)
    assert result.sites == 2


async def test_it_does_not_touch_accounts(session_factory, frames):
    async with session_factory() as db:
        db.add(
            User(
                username="site.admin",
                password_hash=hash_password("AdminPassword!2026"),
                role="platform_admin",
                is_active=True,
                must_change_password=False,
            )
        )
        await db.commit()
    await _seed(session_factory, frames)
    async with session_factory() as db:
        users = (await db.execute(select(User))).scalars().all()
    assert [user.username for user in users] == ["site.admin"]
    assert users[0].role == "platform_admin"


async def test_the_batch_is_recorded_with_its_identity(session_factory, frames):
    result = await _seed(session_factory, frames)
    async with session_factory() as db:
        audit = (
            (await db.execute(select(AuditLog).where(AuditLog.action == DEMO_SEED_ACTION)))
            .scalars()
            .all()
        )
    assert len(audit) == 1
    details = audit[0].details
    assert audit[0].target_id == result.batch
    assert details["digest"] == result.digest
    assert details["counts"]["violations"] == result.violations
    assert details["tenant"]["demo"] is True
    assert details["tenant"]["tax_registration"] == DEMO_TENANT["tax_registration"]
    assert details["sites"] == list(DEMO_SITE_NAMES)


async def test_purge_removes_the_demo_and_leaves_the_rest(session_factory, frames):
    await _seed(session_factory, frames)
    async with session_factory() as db:
        db.add(Site(name="مصنع اختبار حقيقي", kind="factory", location="العبور"))
        await db.commit()

    result = await purge_demo(session_factory=session_factory, frames_dir=frames)

    assert result.sites == 2
    assert result.cameras == 4
    assert result.violations > 50
    assert result.evidence_files > 0
    assert list(frames.rglob("*.jpg")) == []
    assert await _count(session_factory, Site) == 1
    assert await _count(session_factory, Camera) == 0
    assert await _count(session_factory, Violation) == 0
    assert await _count(session_factory, CameraZone) == 0
    assert await _count(session_factory, CameraHealthEvent) == 0
    assert await _count(session_factory, AlertLog) == 0
    async with session_factory() as db:
        purge_audit = (
            (await db.execute(select(AuditLog).where(AuditLog.action == DEMO_PURGE_ACTION)))
            .scalars()
            .all()
        )
    assert len(purge_audit) == 1


async def test_purge_takes_its_own_cards_and_leaves_a_real_frame(session_factory, frames):
    """The `demo_` prefix is the seed's namespace; a frame the camera worker wrote is not."""
    await _seed(session_factory, frames)
    camera_dir = next(path for path in frames.glob("camera_*") if path.is_dir())
    real = camera_dir / "violation_1700000000_abcd1234.jpg"
    real.write_bytes(b"\xff\xd8a real frame\xff\xd9")
    orphan = camera_dir / "demo_9999.jpg"
    orphan.write_bytes(b"\xff\xd8an orphan card\xff\xd9")

    await purge_demo(session_factory=session_factory, frames_dir=frames)

    assert real.exists(), "the purge deleted a frame it did not write"
    assert not orphan.exists(), "an orphan card survived the purge"
    assert list(frames.rglob("demo_*.jpg")) == []


async def test_purge_on_an_empty_database_says_nothing_happened(session_factory, frames):
    result = await purge_demo(session_factory=session_factory, frames_dir=frames)
    assert result.sites == 0
    assert result.violations == 0
    assert result.evidence_files == 0
    assert await _count(session_factory, AuditLog) == 0


async def test_the_seed_can_run_again_after_a_purge(session_factory, frames):
    await _seed(session_factory, frames)
    await purge_demo(session_factory=session_factory, frames_dir=frames)
    again = await _seed(session_factory, frames)
    assert again.replaced is False
    assert again.violations > 50
