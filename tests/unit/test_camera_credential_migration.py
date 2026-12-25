"""Upgrading an existing database must move the passwords it finds into the vault.

A database created before this change holds `rtsp://user:pass@host` in `source_uri`.
The migration moves that pair into the encrypted column and rewrites the URI, and it
refuses to run without a key instead of leaving a password it cannot protect.
"""

from __future__ import annotations

import base64
import secrets
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.core.config import settings
from app.db.secret_box import decrypt_credentials

SECRET = "Legacy-Camera-Pass"
PREVIOUS_REVISION = "20261216scope"


@pytest.fixture
def key(monkeypatch):
    value = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", value)
    return value


def _config() -> Config:
    return Config(str(Path("alembic.ini").resolve()))


def _seed_legacy_row(db_path: Path) -> None:
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO cameras (name, source_type, source_uri, auth_mode, "
                "enabled_classes, is_active, created_at) "
                "VALUES (:name, :kind, :uri, 'basic', '[]', 0, :created)"
            ),
            {
                "name": "Legacy",
                "kind": "rtsp",
                "uri": f"rtsp://operator:{SECRET}@192.168.10.20:554/live",
                "created": "2026-12-01 00:00:00.000000",
            },
        )
    engine.dispose()


def test_upgrade_encrypts_an_existing_plaintext_password(tmp_path, monkeypatch, key):
    db_path = tmp_path / "legacy.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    # The migration role is this same file. A test that migrates must not inherit the
    # ambient MIGRATION_DATABASE_URL: in the postgres job it is the Postgres test database,
    # so alembic migrated that one and this file stayed empty.
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    config = _config()
    command.upgrade(config, PREVIOUS_REVISION)
    _seed_legacy_row(db_path)

    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        uri, encrypted = conn.execute(
            text("SELECT source_uri, source_credentials_enc FROM cameras")
        ).fetchone()
    engine.dispose()

    assert SECRET not in uri
    assert uri == "rtsp://192.168.10.20:554/live"
    assert SECRET not in (encrypted or "")
    assert decrypt_credentials(encrypted, camera_id=1) == ("operator", SECRET)


def test_upgrade_refuses_to_run_without_a_key(tmp_path, monkeypatch):
    db_path = tmp_path / "nokey.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", "")
    config = _config()
    command.upgrade(config, PREVIOUS_REVISION)
    _seed_legacy_row(db_path)

    with pytest.raises(Exception, match="CAMERA_CREDENTIAL_KEY"):
        command.upgrade(config, "head")

    # the row is untouched, so setting the key and upgrading again completes the move
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        uri = conn.execute(text("SELECT source_uri FROM cameras")).scalar_one()
    engine.dispose()
    assert SECRET in uri


def test_an_upgraded_database_upgrades_again_without_touching_the_secret(
    tmp_path, monkeypatch, key
):
    db_path = tmp_path / "twice.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    config = _config()
    command.upgrade(config, PREVIOUS_REVISION)
    _seed_legacy_row(db_path)
    command.upgrade(config, "head")

    command.upgrade(config, "head")  # a restart runs the same migration chain again

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        uri, encrypted = conn.execute(
            text("SELECT source_uri, source_credentials_enc FROM cameras")
        ).fetchone()
    engine.dispose()
    assert SECRET not in uri
    assert decrypt_credentials(encrypted, camera_id=1) == ("operator", SECRET)
