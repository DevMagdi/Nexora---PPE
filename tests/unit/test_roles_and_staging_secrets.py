"""The role column is a closed set, and the staging secret policy.

Two product calls from Mo's list. The role was free text in the database (the API already
validated it on write), and staging accepted a default secret where production refused
one.
"""

from __future__ import annotations

import secrets
import sqlite3

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.core.config import Settings

PREVIOUS_REVISION = "20261217camcred"


def _base_secrets() -> dict[str, str]:
    return {
        "JWT_SECRET": secrets.token_urlsafe(48),
        "BOOTSTRAP_PASSWORD": "Str0ng-Bootstrap-Pass-2026",
        "BACKUP_ENCRYPTION_KEY": secrets.token_urlsafe(32),
        "CAMERA_CREDENTIAL_KEY": secrets.token_urlsafe(32),
        "AUDIT_CHAIN_KEY": secrets.token_urlsafe(32),
    }


def _production(**overrides) -> Settings:
    values = {
        "APP_ENV": "prod",
        "CORS_ORIGINS": "https://nexora.example",
        "ALLOWED_HOSTS": "nexora.example",
        "ALLOWED_RTSP_PREFIXES": "rtsp://192.168.10.",
        "ALLOWED_VIDEO_DIR": "/var/nexora/videos",
        "BACKUP_DIR": "/var/nexora/backups",
        **_base_secrets(),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_staging_now_requires_the_same_explicit_secrets_as_production():
    """With nothing configured, the refusal names every secret that is missing at once."""
    with pytest.raises(ValueError, match="staging requires explicitly configured secrets"):
        Settings(
            _env_file=None,
            APP_ENV="staging",
            ALLOWED_RTSP_PREFIXES="rtsp://192.168.10.",
            ALLOWED_VIDEO_DIR="/var/nexora/videos",
        )

    values = {
        "APP_ENV": "staging",
        "AUDIT_CHAIN_KEY": "a" * 43,
        "ALLOWED_RTSP_PREFIXES": "rtsp://192.168.10.",
        "ALLOWED_VIDEO_DIR": "/var/nexora/videos",
    }
    with pytest.raises(ValueError, match="staging requires explicitly configured secrets"):
        Settings(_env_file=None, **values)


def test_staging_then_refuses_a_chain_key_borrowed_from_the_jwt_secret():
    """Every secret set but the chain key: the refusal names the rotation consequence."""
    with pytest.raises(ValueError, match="rotation"):
        Settings(
            _env_file=None,
            APP_ENV="staging",
            ALLOWED_RTSP_PREFIXES="rtsp://192.168.10.",
            ALLOWED_VIDEO_DIR="/var/nexora/videos",
            JWT_SECRET=secrets.token_urlsafe(48),
            BOOTSTRAP_PASSWORD="Str0ng-Bootstrap-Pass-2026",
            BACKUP_ENCRYPTION_KEY=secrets.token_urlsafe(32),
            CAMERA_CREDENTIAL_KEY=secrets.token_urlsafe(32),
        )


def test_staging_starts_with_real_secrets():
    settings = Settings(
        _env_file=None,
        APP_ENV="staging",
        CORS_ORIGINS="https://staging.nexora.example",
        ALLOWED_HOSTS="staging.nexora.example",
        ALLOWED_RTSP_PREFIXES="rtsp://192.168.10.",
        ALLOWED_VIDEO_DIR="/var/nexora/videos",
        BACKUP_DIR="/var/nexora/backups",
        **_base_secrets(),
    )
    assert settings.APP_ENV == "staging"


@pytest.mark.parametrize(
    "name",
    ["BOOTSTRAP_PASSWORD", "BACKUP_ENCRYPTION_KEY", "CAMERA_CREDENTIAL_KEY"],
)
def test_a_placeholder_secret_is_refused_in_production(name):
    with pytest.raises(ValueError, match=f"{name} looks like a placeholder"):
        _production(**{name: "changeme-please"})


def test_a_placeholder_jwt_secret_is_refused_by_the_strength_check_first():
    with pytest.raises(ValueError, match="JWT_SECRET"):
        _production(JWT_SECRET="changeme-please")


def test_a_placeholder_secret_is_refused_in_staging_too():
    with pytest.raises(ValueError, match="placeholder"):
        Settings(
            _env_file=None,
            APP_ENV="staging",
            CORS_ORIGINS="https://staging.nexora.example",
            ALLOWED_HOSTS="staging.nexora.example",
            ALLOWED_RTSP_PREFIXES="rtsp://192.168.10.",
            ALLOWED_VIDEO_DIR="/var/nexora/videos",
            **{**_base_secrets(), "CAMERA_CREDENTIAL_KEY": "example-key"},
        )


def test_dev_still_starts_without_any_of_them():
    assert Settings(_env_file=None, APP_ENV="dev").APP_ENV == "dev"


def _upgrade_to(db_path, revision: str) -> Config:
    config = Config("alembic.ini")
    command.upgrade(config, revision)
    return config


def test_the_role_constraint_is_added_when_every_role_is_known(tmp_path, monkeypatch):
    from app.core.config import settings as app_settings

    db_path = tmp_path / "roles_ok.db"
    monkeypatch.setattr(app_settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    # The migration role is this same file. A test that migrates must not inherit the
    # ambient MIGRATION_DATABASE_URL: in the postgres job it is the Postgres test database,
    # so alembic migrated that one and this file stayed empty.
    monkeypatch.setattr(app_settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    config = _upgrade_to(db_path, PREVIOUS_REVISION)
    with sqlite3.connect(db_path) as db:
        for role in ("admin", "supervisor", "viewer"):
            db.execute(
                "INSERT INTO users(username,password_hash,role,is_active,must_change_password,"
                "token_version,created_at) VALUES (?,?,?,1,0,0,'2026-01-01')",
                (role, "hash", role),
            )

    command.upgrade(config, "head")

    with sqlite3.connect(db_path) as db, pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO users(username,password_hash,role,is_active,must_change_password,"
            "token_version,created_at) VALUES ('x','h','root',1,0,0,'2026-01-01')"
        )


def test_an_unknown_role_is_reported_and_left_alone(tmp_path, monkeypatch, caplog):
    from app.core.config import settings as app_settings

    db_path = tmp_path / "roles_bad.db"
    monkeypatch.setattr(app_settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setattr(app_settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    config = _upgrade_to(db_path, PREVIOUS_REVISION)
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO users(username,password_hash,role,is_active,must_change_password,"
            "token_version,created_at) VALUES ('legacy','hash','operator',1,0,0,'2026-01-01')"
        )

    command.upgrade(config, "head")

    with sqlite3.connect(db_path) as db:
        # the account keeps its value: nothing is rewritten behind the operator's back
        assert db.execute("SELECT role FROM users").fetchone()[0] == "operator"
        # and the constraint was not added, so the row stays readable and writable
        db.execute("UPDATE users SET role = 'operator' WHERE username = 'legacy'")


def test_an_existing_legacy_role_is_rewritten_to_its_catalogue_name(tmp_path, monkeypatch):
    from app.core.config import settings as app_settings

    db_path = tmp_path / "roles_keep.db"
    monkeypatch.setattr(app_settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setattr(app_settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    config = _upgrade_to(db_path, PREVIOUS_REVISION)
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO users(username,password_hash,role,is_active,must_change_password,"
            "token_version,created_at) VALUES ('boss','hash','admin',1,0,0,'2026-01-01')"
        )

    command.upgrade(config, "head")

    with sqlite3.connect(db_path) as db:
        # 20261228 rewrites the legacy names in the same transaction, so nobody is locked out
        # and no row keeps a name the catalogue does not publish.
        assert db.execute("SELECT role FROM users").fetchall() == [("platform_admin",)]


def _requirements_with_includes(path, seen=None):
    """A requirements file's lines plus everything its ``-r`` includes name.

    prod.txt states the web process by including web.txt, which includes runtime.txt: the
    packages are installed through the include, so a test that reads only prod.txt and greps
    it for a name would fail on a correct tree. It did exactly that when prod.txt became the
    web profile. Reading the include is what keeps this test protecting the thing it was
    written to protect - that the sync driver Alembic needs is still installed.
    """
    from pathlib import Path

    resolved = Path(path).resolve()
    seen = seen if seen is not None else set()
    if resolved in seen:
        return []
    seen.add(resolved)
    lines = []
    for raw in resolved.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("-r "):
            lines.extend(_requirements_with_includes(resolved.parent / line[3:].strip(), seen))
        else:
            lines.append(line)
    return lines


def test_psycopg2_is_still_needed_by_the_migrations():
    """The audit called psycopg2-binary unused; it is the sync driver Alembic uses."""
    env_py = (__import__("pathlib").Path("migrations/env.py")).read_text()
    assert "postgresql+psycopg2" in env_py
    installed = _requirements_with_includes("requirements/prod.txt")
    assert any(line.startswith("psycopg2-binary") for line in installed), installed


def test_the_users_table_rejects_an_unknown_role_on_a_fresh_install(tmp_path):
    from app.db.models import Base

    db_path = tmp_path / "fresh.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    from sqlalchemy.exc import IntegrityError

    with engine.begin() as conn, pytest.raises(IntegrityError):
        conn.execute(
            text(
                "INSERT INTO users(username,password_hash,role,is_active,"
                "must_change_password,token_version) VALUES ('x','h','root',1,0,0)"
            )
        )
    engine.dispose()
