from __future__ import annotations

import logging

import sqlalchemy as sa

from app.core.config import settings
from app.db.migration_runtime import migration_connect_args, set_migration_lock_timeout


def test_migration_connect_timeout_uses_dbapi_specific_parameter():
    assert migration_connect_args("mssql+pyodbc://user:pass@db/app", 7) == {"timeout": 7}
    assert migration_connect_args("postgresql+psycopg2://user:pass@db/app", 7) == {
        "connect_timeout": 7
    }
    assert migration_connect_args("sqlite:///./test.db", 7) == {"timeout": 7}
    assert migration_connect_args("unknown://host/db", 7) == {}


def test_migration_sets_sql_server_lock_timeout_only_for_sql_server():
    class FakeConnection:
        def __init__(self):
            self.statements: list[str] = []

        def exec_driver_sql(self, statement: str) -> None:
            self.statements.append(statement)

        def commit(self) -> None:
            self.statements.append("<commit>")

    connection = FakeConnection()
    set_migration_lock_timeout(connection, "mssql+pyodbc://user:pass@db/app", 2500)
    assert connection.statements == ["SET LOCK_TIMEOUT 2500", "<commit>"]

    set_migration_lock_timeout(connection, "sqlite:///./test.db", 2500)
    assert connection.statements == ["SET LOCK_TIMEOUT 2500", "<commit>"]


def test_migration_lock_timeout_is_never_interpolated_as_sql():
    class FakeConnection:
        def exec_driver_sql(self, statement: str) -> None:
            raise AssertionError("invalid timeout must be rejected before executing SQL")

    try:
        set_migration_lock_timeout(
            FakeConnection(),
            "mssql+pyodbc://user:pass@db/app",
            "1; DROP TABLE users",  # type: ignore[arg-type]
        )
    except (TypeError, ValueError):
        pass
    else:  # pragma: no cover - assertion branch
        raise AssertionError("non-numeric lock timeout was accepted")


async def test_alembic_upgrade_applies_the_full_schema_to_sqlite(tmp_path, monkeypatch):
    from app.main import upgrade_database

    app_logger = logging.getLogger("app.main")
    root_logger = logging.getLogger()
    previous_root_level = root_logger.level
    root_logger.setLevel(logging.INFO)
    database_path = tmp_path / "migration-test.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{database_path.as_posix()}")
    # The migration role is this same file. A test that migrates must not inherit the
    # ambient MIGRATION_DATABASE_URL: in the postgres job it is the Postgres test database,
    # so alembic migrated that one and this file stayed empty.
    monkeypatch.setattr(
        settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{database_path.as_posix()}"
    )

    try:
        await upgrade_database()
        assert app_logger.disabled is False
        assert app_logger.isEnabledFor(logging.INFO)
        assert root_logger.level == logging.INFO
    finally:
        root_logger.setLevel(previous_root_level)

    engine = sa.create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        inspector = sa.inspect(engine)
        assert {
            "users",
            "cameras",
            "violations",
            "alert_log",
            "audit_logs",
            "alert_sound_settings",
        }.issubset(set(inspector.get_table_names()))
        user_columns = {column["name"] for column in inspector.get_columns("users")}
        assert {"role", "is_active", "must_change_password", "token_version"}.issubset(user_columns)
        # A zone carries the hours a restricted zone is armed for. Checked here because this
        # is the only test that runs the chain rather than building the schema from the models.
        zone_columns = {column["name"] for column in inspector.get_columns("camera_zones")}
        assert {"kind", "window_mode", "window_days", "window_start", "window_end"}.issubset(
            zone_columns
        )
        with engine.connect() as connection:
            revision = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        # Against alembic's own head, not a literal: a new revision used to fail this test
        # with a message about a stale string rather than about the schema.
        from alembic.config import Config as AlembicConfig
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(AlembicConfig("alembic.ini")).get_current_head()
        assert revision == head
    finally:
        engine.dispose()


def test_migrations_run_as_the_migration_role_when_one_is_configured(monkeypatch):
    """The serving role must not need DDL rights: migrations run as their own role."""
    from app.core.config import settings
    from app.db.session import migration_database_url, to_sync_url

    monkeypatch.setattr(
        settings,
        "DATABASE_URL",
        "postgresql+asyncpg://nexora_app:app@db:5432/nexora",
    )
    monkeypatch.setattr(
        settings,
        "MIGRATION_DATABASE_URL",
        "postgresql+asyncpg://nexora_migrate:mig@db:5432/nexora",
    )
    assert to_sync_url(migration_database_url()) == (
        "postgresql+psycopg2://nexora_migrate:mig@db:5432/nexora"
    )

    # With no separate role the single configured URL is used, which is what a small
    # installation has.
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", "")
    assert to_sync_url(migration_database_url()) == (
        "postgresql+psycopg2://nexora_app:app@db:5432/nexora"
    )
