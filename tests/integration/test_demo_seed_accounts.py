"""The demo logins the seed ships with, and what a second run does to them.

The complaint this answers is a demonstration nobody can walk through: a fresh installation
with data but no account that can see the site it belongs to. The rule under test is the one
that made two violations invisible - a zone-confined account's zone has to be a zone that
really exists on its site - and the rule that keeps the seed re-runnable: a second run
corrects an account instead of creating a second one.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, select

from app.core.auth import hash_password
from app.db.models import Camera, CameraZone, Site, User
from app.demo import seed_demo
from app.demo.plan import DEMO_ACCOUNTS, DEMO_PORTFOLIO

ANCHOR = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)


class _SharedSession:
    def __init__(self, session) -> None:
        self._session = session

    def __call__(self):
        session = self._session

        class _Context:
            async def __aenter__(self):
                return session

            async def __aexit__(self, *_exc) -> bool:
                return False

        return _Context()


@pytest.fixture
async def run_seed(db_session, tmp_path, monkeypatch):
    from app.core.config import settings

    frames = tmp_path / "violation_frames"
    monkeypatch.setattr(settings, "FRAMES_DIR", str(frames))
    monkeypatch.setenv("DEMO_ACCOUNT_PASSWORD", "demo-password-for-the-test-only")

    async def run() -> None:
        await seed_demo(
            anchor=ANCHOR,
            session_factory=_SharedSession(db_session),
            frames_dir=frames,
            app_env="dev",
        )

    return run


async def _demo_users(db):
    return (await db.execute(select(User).where(User.username.like("demo-%")))).scalars().all()


async def test_every_demo_account_exists_once_with_a_real_zone(db_session, run_seed):
    await run_seed()
    await run_seed()  # the second run is the point: it must correct, not duplicate

    users = await _demo_users(db_session)
    assert sorted(user.username for user in users) == sorted(a.username for a in DEMO_ACCOUNTS)

    by_name = {user.username: user for user in users}
    for definition in DEMO_ACCOUNTS:
        user = by_name[definition.username]
        assert user.role == definition.role
        assert user.is_active is True
        # A demo login that demands a password change on first use is a demo nobody walks.
        assert user.must_change_password is False
        if definition.zone_from_camera is not None:
            assert user.zone, f"{user.username} is zone-confined and has no zone"
            # The zone is a name a camera on this site actually carries.
            exists = (
                await db_session.execute(
                    select(func.count())
                    .select_from(CameraZone)
                    .join(Camera, Camera.id == CameraZone.camera_id)
                    .where(Camera.site_id == user.site_id, CameraZone.name == user.zone)
                )
            ).scalar_one()
            assert exists > 0, f"{user.username} is scoped to {user.zone!r}, which no camera has"
        else:
            assert user.zone is None
        if definition.site_index is None:
            assert user.site_id is None
        else:
            assert user.site_id is not None


async def test_a_second_run_puts_a_drifted_demo_account_back(db_session, run_seed):
    await run_seed()
    officer = (
        await db_session.execute(select(User).where(User.username == "demo-hse_officer"))
    ).scalar_one()
    # Someone cleared the zone by hand, or a migration dropped it. The seed restores it.
    officer.zone = None
    officer.is_active = False
    officer.locked_until = datetime(2030, 1, 1)
    await db_session.commit()

    await run_seed()

    officer = (
        await db_session.execute(select(User).where(User.username == "demo-hse_officer"))
    ).scalar_one()
    assert officer.zone
    assert officer.is_active is True
    assert officer.locked_until is None


async def test_the_seed_leaves_an_operators_own_account_alone(db_session, run_seed):
    operator = User(
        username="plant.manager",
        password_hash=hash_password("not-the-seeds-business"),
        role="site_admin",
        is_active=True,
    )
    db_session.add(operator)
    await db_session.commit()

    await run_seed()
    await run_seed()

    operator = (
        await db_session.execute(select(User).where(User.username == "plant.manager"))
    ).scalar_one()
    assert operator.is_active is True
    assert operator.role == "site_admin"


async def test_the_portfolio_owner_reads_both_plants_and_the_site_admin_reads_one(
    test_client, db_session, run_seed
):
    """The role exists for the cross-site view, so the demo has to give it two sites to view.

    This is the defect it replaces: a portfolio owner seeded without a portfolio key, which the
    role's own deny-closed rule turns into an empty installation - an account that exists and
    can do nothing, which is the shape of every bug this file was written for.
    """
    from tests.support import auth_headers

    await run_seed()

    sites = (await db_session.execute(select(Site))).scalars().all()
    assert len(sites) == 2
    assert {site.portfolio for site in sites} == {DEMO_PORTFOLIO}
    owner = (
        await db_session.execute(select(User).where(User.username == "demo-portfolio_owner"))
    ).scalar_one()
    assert owner.portfolio == DEMO_PORTFOLIO

    owner_sites = await test_client.get(
        "/api/v1/sites", headers=await auth_headers(db_session, owner)
    )
    assert owner_sites.status_code == 200, owner_sites.text
    assert len(owner_sites.json()) == 2

    site_admin = (
        await db_session.execute(select(User).where(User.username == "demo-site_admin"))
    ).scalar_one()
    admin_sites = await test_client.get(
        "/api/v1/sites", headers=await auth_headers(db_session, site_admin)
    )
    assert admin_sites.status_code == 200, admin_sites.text
    assert len(admin_sites.json()) == 1


async def test_the_demo_seeds_a_login_for_every_role(db_session, run_seed):
    """Twelve logins, one per catalogue role: the demo is the installation we demonstrate."""
    from app.core.roles import ROLES

    await run_seed()
    users = await _demo_users(db_session)
    assert {user.role for user in users} == set(ROLES)

    for user in users:
        if user.role in {"contractor_admin", "contractor_user"}:
            assert user.access_expires_at is not None, user.username
        else:
            assert user.access_expires_at is None, user.username


async def test_a_run_without_a_password_does_not_delete_the_logins(
    db_session, tmp_path, monkeypatch
):
    """Seeding the data again without the password must not wipe the accounts.

    It used to: `_delete_demo_rows` removed every demo login unconditionally while
    `_seed_accounts` wrote none without DEMO_ACCOUNT_PASSWORD, so a re-seed turned twelve
    accounts into zero - a footgun in the demo we show clients.
    """
    from app.core.config import settings
    from app.demo import seed_demo

    frames = tmp_path / "frames_no_password"
    monkeypatch.setattr(settings, "FRAMES_DIR", str(frames))
    monkeypatch.setenv("DEMO_ACCOUNT_PASSWORD", "demo-password-for-the-test-only")

    class _Shared:
        def __call__(self):
            session = db_session

            class _Context:
                async def __aenter__(self):
                    return session

                async def __aexit__(self, *_exc) -> bool:
                    return False

            return _Context()

    await seed_demo(anchor=ANCHOR, session_factory=_Shared(), frames_dir=frames, app_env="dev")
    before = await _demo_users(db_session)
    assert len(before) == len(DEMO_ACCOUNTS)

    monkeypatch.delenv("DEMO_ACCOUNT_PASSWORD", raising=False)
    await seed_demo(anchor=ANCHOR, session_factory=_Shared(), frames_dir=frames, app_env="dev")
    after = await _demo_users(db_session)
    assert len(after) == len(before)


async def test_the_seed_reads_the_zones_the_database_carries_not_the_plan(db_session, run_seed):
    """A plan and a database that disagree about zone names stop the run.

    The hosted demo is the case this is for: the accounts carried «خط التعبئة» while the site's
    only camera carried «منطقة التحميل» and «منطقة محظورة». Every check passed, because both
    names are plausible and nothing compared them, and the accounts saw an empty queue.
    """
    from app.demo.plan import build_plan
    from app.demo.seed import DemoSeedRefused, assert_account_zones_exist

    await run_seed()

    # The same installation, re-drawn the way another path would: the zones the accounts carry
    # are gone from the cameras.
    await db_session.execute(delete(CameraZone))
    await db_session.commit()

    with pytest.raises(DemoSeedRefused) as refused:
        await assert_account_zones_exist(db_session, build_plan(ANCHOR))
    message = str(refused.value)
    assert "which no camera" in message
    assert "(no zones)" in message
    # The refusal names the account and the zone, so the person can fix it without guessing.
    assert "demo-" in message
