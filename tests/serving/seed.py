"""Seed the serving stage's database with the rows the real-API specs need.

`frontend/tests/e2e/users-real.spec.ts` addresses accounts by id (user 1 is the signed-in
administrator, user 2 is the supervisor whose role and site scope it edits) and signs in as
`line.supervisor` with a literal password. That contract has to exist in the database before
the browser starts, and it is the only thing this script creates.

This is not the demo dataset. It is the smallest deterministic set of rows those two specs
address, it asserts the ids it depends on instead of assuming them, and it is safe to run twice:
every row is matched by its natural key and rewritten to the same values.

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
from app.core.roles import normalise_role
from app.db.models import Site, User, utc_now
from app.db.secret_box import encrypt_text
from app.db.session import AsyncSessionLocal

SITE_NAME = "مصنع اختبار حقيقي"
ADMIN_USERNAME = "site.admin"
ADMIN_ID = 1
SUPERVISOR_USERNAME = "line.supervisor"
# The literal `users-real.spec.ts` signs in with, so it is a fixture, not a secret.
SUPERVISOR_PASSWORD = "LineSupervisor!2026"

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

        print(
            json.dumps(
                {
                    "site": SITE_NAME,
                    "totp_secret": SERVING_TOTP_SECRET,
                    "users": [
                        {"id": admin.id, "username": admin.username, "role": admin.role},
                        {
                            "id": supervisor.id,
                            "username": supervisor.username,
                            "role": supervisor.role,
                        },
                    ],
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
