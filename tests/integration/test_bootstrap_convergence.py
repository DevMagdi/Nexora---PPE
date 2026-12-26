"""Two starters against one database must converge on one bootstrap administrator.

A rolling restart starts the new process before the old one has stopped, so both run the
startup check at once. `ensure_bootstrap_user` read the users table and then inserted without
a lock or a conflict clause, so when two processes passed the read together the second one
died at startup on the unique username index and the site stayed down until somebody started
it by hand.

Two real processes and one real database, because the defect is the race: the window between
the read and the insert is the password hash, which is hundreds of milliseconds wide, and a
single process cannot stand where the deployment stands.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.db.models import User

REPO_ROOT = Path(__file__).resolve().parents[2]

# Both children leave the gate together, so both pass the empty-table read before either has
# inserted. Each one exits non-zero if its startup failed, which is what the second process
# does today.
CHILD = """
import asyncio
import os
import sys

from app.db.repository import ensure_bootstrap_user

gate_dir, me = sys.argv[1], sys.argv[2]


async def main() -> None:
    open(os.path.join(gate_dir, me), "w").close()
    while len(os.listdir(gate_dir)) < 2:
        await asyncio.sleep(0.002)
    await ensure_bootstrap_user("bootstrap.admin", "SecureBootstrap!2026")


asyncio.run(main())
"""


async def test_two_starters_converge_on_one_bootstrap_administrator(db_session, tmp_path):
    gate = tmp_path / "gate"
    gate.mkdir()
    environment = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}

    children = [
        subprocess.Popen(  # noqa: S603 - this test's own interpreter and its own script
            [sys.executable, "-c", CHILD, str(gate), str(index)],
            cwd=str(REPO_ROOT),
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for index in (0, 1)
    ]

    results = await asyncio.gather(
        *(asyncio.to_thread(child.communicate, 120) for child in children)
    )
    for index, (child, (output, _)) in enumerate(zip(children, results, strict=True)):
        assert child.returncode == 0, f"starter {index} died:\n{output}"

    count = await db_session.scalar(select(func.count()).select_from(User))
    assert count == 1, f"two starters left {count} users behind"


class _DriverError(Exception):
    """The shape asyncpg's UniqueViolationError exposes: sqlstate and constraint name."""

    def __init__(self, message: str, *, sqlstate: str | None, constraint_name: str | None = None):
        super().__init__(message)
        self.sqlstate = sqlstate
        self.constraint_name = constraint_name


def _integrity_error(*, sqlstate: str | None, constraint: str | None, message: str = ""):
    from sqlalchemy.exc import IntegrityError

    return IntegrityError(
        "INSERT INTO users ...",
        {},
        _DriverError(message, sqlstate=sqlstate, constraint_name=constraint),
    )


def test_only_the_username_unique_violation_counts_as_convergence():
    """A different integrity failure in a populated database is not "another starter won"."""
    from app.db.repository import _lost_the_bootstrap_insert

    assert _lost_the_bootstrap_insert(
        _integrity_error(sqlstate="23505", constraint="ix_users_username")
    )
    # A foreign key or check violation says the installation is broken, not that it is shared.
    assert not _lost_the_bootstrap_insert(_integrity_error(sqlstate="23503", constraint=None))
    # A unique violation somewhere else is somebody else's constraint.
    assert not _lost_the_bootstrap_insert(
        _integrity_error(sqlstate="23505", constraint="ix_sites_name")
    )
    # Drivers that do not expose the constraint name the column instead.
    assert _lost_the_bootstrap_insert(
        _integrity_error(
            sqlstate=None, constraint=None, message="UNIQUE constraint failed: users.username"
        )
    )


async def test_a_lost_race_is_only_convergence_when_this_username_exists(db_session, monkeypatch):
    """The re-read asks for this starter's own name, not for any user at all.

    A starter configured with a different BOOTSTRAP_USERNAME must not read somebody else's row
    as its own administrator and carry on: it would serve a site with no account it knows.
    """
    from app.db import session as db_session_module
    from app.db.repository import ensure_bootstrap_user

    class RacedSession:
        """A session whose insert loses the race, and whose table then holds another name."""

        def __init__(self, existing: str | None) -> None:
            self.existing = existing
            self.rolled_back = False
            self.scalar_calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def execute(self, _statement):
            class Empty:
                def scalar_one_or_none(self):
                    return None

            return Empty()

        def add(self, _row):
            return None

        async def commit(self):
            raise _integrity_error(sqlstate="23505", constraint="ix_users_username")

        async def rollback(self):
            self.rolled_back = True

        async def scalar(self, _statement):
            # First read is the "does this account exist" check, which must miss for the race
            # to happen; the second is the re-read after the lost insert.
            self.scalar_calls += 1
            if self.scalar_calls == 1:
                return None
            return 7 if self.existing == "bootstrap.admin" else None

    other_name = RacedSession(existing="someone.else")
    monkeypatch.setattr(db_session_module, "AsyncSessionLocal", lambda: other_name)
    with pytest.raises(Exception, match="ix_users_username|INSERT INTO users"):
        await ensure_bootstrap_user("bootstrap.admin", "SecureBootstrap!2026")

    own_name = RacedSession(existing="bootstrap.admin")
    monkeypatch.setattr(db_session_module, "AsyncSessionLocal", lambda: own_name)
    await ensure_bootstrap_user("bootstrap.admin", "SecureBootstrap!2026")
    assert own_name.rolled_back
