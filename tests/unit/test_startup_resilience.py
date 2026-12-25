"""Boot-time behaviour for an unattended install.

A client install starts the API and the database together, and a managed instance can
refuse the first connections. Startup used to die on the first failure, which for an
unattended site means a dead service until a human notices. It now retries a bounded
number of times and then still fails closed with the same clear message.
"""

from __future__ import annotations

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from app.core.config import settings
from app.main import _database_startup


async def test_startup_waits_for_a_database_that_arrives_late(monkeypatch):
    monkeypatch.setattr(settings, "DB_STARTUP_RETRY_ATTEMPTS", 5)
    monkeypatch.setattr(settings, "DB_STARTUP_RETRY_DELAY_SECONDS", 0)
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("connection refused")

    await _database_startup("database migrations", flaky)

    assert calls["n"] == 3


async def test_startup_still_fails_closed_when_the_database_never_arrives(monkeypatch):
    monkeypatch.setattr(settings, "DB_STARTUP_RETRY_ATTEMPTS", 3)
    monkeypatch.setattr(settings, "DB_STARTUP_RETRY_DELAY_SECONDS", 0)
    calls = {"n": 0}

    async def dead():
        calls["n"] += 1
        raise ConnectionError("connection refused")

    with pytest.raises(ConnectionError):
        await _database_startup("database migrations", dead)

    assert calls["n"] == 3  # bounded, not an endless retry loop


def test_migrations_can_run_twice_and_the_schema_stays_intact(tmp_path, monkeypatch):
    db_path = tmp_path / "twice.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    # The migration role is this same file. A test that migrates must not inherit the
    # ambient MIGRATION_DATABASE_URL: in the postgres job it is the Postgres test database,
    # so alembic migrated that one and this file stayed empty.
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    config = Config(str(__import__("pathlib").Path("alembic.ini").resolve()))

    command.upgrade(config, "head")
    first = set(inspect(create_engine(f"sqlite:///{db_path}")).get_table_names())

    command.upgrade(config, "head")  # a restart runs this again on the same database
    second = set(inspect(create_engine(f"sqlite:///{db_path}")).get_table_names())

    assert first == second
    assert {"cameras", "violations", "users", "alert_log", "sites"} <= second
