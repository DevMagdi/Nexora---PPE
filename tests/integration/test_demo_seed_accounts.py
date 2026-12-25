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
from sqlalchemy import func, select

from app.core.auth import hash_password
from app.db.models import Camera, CameraZone, User
from app.demo import seed_demo
from app.demo.plan import DEMO_ACCOUNTS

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
