"""Seed the serving stage's database with the rows the real-API specs need.

`frontend/tests/e2e/users-real.spec.ts` addresses accounts by id (user 1 is the signed-in
administrator, user 2 is the supervisor whose role and site scope it edits, user 3 is the second
administrator the level rule needs a target for) and signs in as `line.supervisor` with a literal
password. That contract has to exist in the database before the browser starts, and it is the only
thing this script creates.

This is not the demo dataset. It is the smallest deterministic set of rows those specs address, it
asserts the ids it depends on instead of assuming them, and it is safe to run twice: every row is
matched by its natural key and rewritten to the same values.

Run with the application's own settings in the environment (DATABASE_URL, BOOTSTRAP_PASSWORD),
after the application has applied its migrations:  python tests/serving/seed.py
"""

from __future__ import annotations

import asyncio
import json
import sys

from sqlalchemy import select

from app.core.auth import hash_password
from app.core.config import settings
from app.core.roles import PLATFORM_ADMIN, normalise_role
from app.db.models import Site, User, utc_now
from app.db.secret_box import encrypt_text
from app.db.session import AsyncSessionLocal

SITE_NAME = "مصنع اختبار حقيقي"
ADMIN_USERNAME = "site.admin"
ADMIN_ID = 1
SUPERVISOR_USERNAME = "line.supervisor"
# The literal `users-real.spec.ts` signs in with, so it is a fixture, not a secret.
SUPERVISOR_PASSWORD = "LineSupervisor!2026"
# The second administrator. `users-real.spec.ts` asserts that an administrator cannot touch an
# account at or above its own level, and that rule needs a target: the signed-in administrator is
# the highest account this script used to write, so the spec had nothing to aim at and skipped.
SECOND_ADMIN_USERNAME = "platform.admin"

# The two accounts the specs sign in as can arm zones and change the vest colour, so they
# need a second factor. In a test stack the seed gives them one it knows, so the specs can
# compute the code instead of a human reading a phone: a fixed base32 seed, confirmed, and
# printed in the output for anything that needs it. Never use this value outside CI.
SERVING_TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
SUPERVISOR_ID = 2


async def _site(session) -> Site:
    site = (await session.execute(select(Site).where(Site.name == SITE_NAME))).scalar_one_or_none()
    if site is None:
        site = Site(name=SITE_NAME, kind="factory", location="CI")
        session.add(site)
        await session.flush()
    return site


async def _user(session, username: str) -> User | None:
    return (
        await session.execute(select(User).where(User.username == username))
    ).scalar_one_or_none()


async def _ensure_second_administrator() -> int:
    """The administrator the level rule needs a target for.

    `users-real.spec.ts` asserts that an administrator cannot touch an account at or above its
    own level. The signed-in administrator is the highest account this seed used to write, so
    the rule had nothing to aim at and the spec skipped - a skip the serving gate refuses,
    because a rule with no fixture is a rule nobody tests.

    Provisioning an administrator is the CLI's job, not the API's: `platform_admin` is not in
    the create payload's list on purpose. So this calls the same function `python -m app.cli
    create-user` calls, and the account carries the CLI's own audit action. Writing the row
    here instead would be a second, quieter provisioning path that could drift from the one an
    installation actually uses.

    Idempotent: the account is matched by its username, and a row that already carries the name
    is rewritten to the values the spec needs rather than left as it was found. A database a
    developer has already used can hold `platform.admin` with a drifted role, or switched off -
    and then the level rule has no target again while this script reports success and the
    serving gate fails pointing at the spec. That is the same contract the rest of this file
    keeps: every row is matched by its natural key and rewritten to the same values.
    """
    from app.cli import _create_user

    async with AsyncSessionLocal() as session:
        existing = await _user(session, SECOND_ADMIN_USERNAME)
        if existing is not None:
            if existing.role != PLATFORM_ADMIN or not existing.is_active:
                existing.role = PLATFORM_ADMIN
                existing.is_active = True
                await session.commit()
            return existing.id
    # Outside that session on purpose: `_create_user` opens its own connection, and two open
    # connections against a SQLite file is a lock, not a fixture.
    user_id, _issued_password = await _create_user(SECOND_ADMIN_USERNAME, PLATFORM_ADMIN)
    return user_id


async def main() -> int:
    async with AsyncSessionLocal() as session:
        site = await _site(session)

        # The application creates the bootstrap administrator on first start with a forced
        # password change. The specs sign in and stay signed in, so that flag is cleared here.
        admin = await _user(session, ADMIN_USERNAME)
        if admin is None:
            print(
                f"no {ADMIN_USERNAME} account: the application did not create its bootstrap "
                "user, so this database is not the fresh one the stage expects",
                file=sys.stderr,
            )
            return 1
        admin.password_hash = hash_password(settings.BOOTSTRAP_PASSWORD)
        # Through the catalogue's own alias table, not a literal: "admin" is a legacy spelling
        # the users CHECK constraint no longer accepts, and the stage that seeds a serving
        # database died on it. The mapping lives in roles.py, so this cannot drift from it.
        admin.role = normalise_role("admin")
        admin.site_id = None
        admin.is_active = True
        admin.must_change_password = False
        admin.totp_secret_enc = encrypt_text(SERVING_TOTP_SECRET)
        admin.totp_confirmed_at = utc_now()
        admin.totp_last_counter = None

        supervisor = await _user(session, SUPERVISOR_USERNAME)
        if supervisor is None:
            supervisor = User(
                username=SUPERVISOR_USERNAME, password_hash="", role="site_supervisor"
            )
            session.add(supervisor)
        supervisor.password_hash = hash_password(SUPERVISOR_PASSWORD)
        supervisor.role = normalise_role("supervisor")
        # A supervisor is a site role, and the API refuses to create one without a site - or to
        # restore one once it holds the role. A seed that wrote the state the product refuses put
        # the spec suite somewhere no person could get to, and a spec that scoped the account
        # left it scoped for the rest of the run.
        supervisor.site_id = site.id
        supervisor.is_active = True
        supervisor.must_change_password = False
        supervisor.totp_secret_enc = encrypt_text(SERVING_TOTP_SECRET)
        supervisor.totp_confirmed_at = utc_now()
        supervisor.totp_last_counter = None

        await session.commit()
        await session.refresh(admin)
        await session.refresh(supervisor)

        # The specs address these two by id. A different id is a fixture the suite will
        # silently edit into the wrong row, so it is a failure here instead.
        if (admin.id, supervisor.id) != (ADMIN_ID, SUPERVISOR_ID):
            print(
                "the specs address user 1 and user 2; this database has "
                f"{admin.username}={admin.id}, {supervisor.username}={supervisor.id}",
                file=sys.stderr,
            )
            return 1

        accounts = [
            {"id": admin.id, "username": admin.username, "role": admin.role},
            {"id": supervisor.id, "username": supervisor.username, "role": supervisor.role},
        ]

    # After the session closes, so the two accounts above keep the ids the specs address.
    second_admin = await _ensure_second_administrator()
    # Not the two ids the specs address by number: the account only has to be a third one, an
    # active administrator, which `_ensure_second_administrator` has just guaranteed. An exact
    # id would fail a developer's non-empty database for a reason nothing depends on.
    if second_admin in (ADMIN_ID, SUPERVISOR_ID):
        print(
            f"{SECOND_ADMIN_USERNAME} must be a third account, not one of the two the specs "
            f"address by id; this database has {SECOND_ADMIN_USERNAME}={second_admin}",
            file=sys.stderr,
        )
        return 1
    accounts.append({"id": second_admin, "username": SECOND_ADMIN_USERNAME, "role": PLATFORM_ADMIN})

    print(
        json.dumps(
            {"site": SITE_NAME, "totp_secret": SERVING_TOTP_SECRET, "users": accounts},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
