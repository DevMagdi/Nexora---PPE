"""Rotating the camera credential key, and sealing every value to its own camera.

Two failures this guards against: a database copy that carries one plant's camera password to
another plant's row, and a key rotation that half-succeeds and leaves rows nobody can open.
"""

from __future__ import annotations

import base64
import json
import secrets

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.core.config import settings
from app.db import secret_box
from app.db.secret_box import CredentialError, decrypt_credentials, encrypt_credentials
from scripts.rotate_camera_key import rotate

SECRET = "Rot@tion-Secret-2026"


def _new_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")


def _legacy_blob(username: str, password: str, key: str) -> str:
    """A value in the pre-binding format: sealed to the key, sealed to no camera."""
    previous = settings.CAMERA_CREDENTIAL_KEY
    settings.CAMERA_CREDENTIAL_KEY = key
    try:
        payload = json.dumps({"username": username, "password": password}).encode()
        nonce = secrets.token_bytes(secret_box.NONCE_SIZE)
        encryptor = secret_box.Cipher(
            secret_box.algorithms.AES(secret_box._key()), secret_box.modes.GCM(nonce)
        ).encryptor()
        encryptor.authenticate_additional_data(secret_box.MAGIC)
        ciphertext = encryptor.update(payload) + encryptor.finalize()
        blob = secret_box.MAGIC + nonce + ciphertext + encryptor.tag
        return secret_box.PREFIX + base64.urlsafe_b64encode(blob).decode()
    finally:
        settings.CAMERA_CREDENTIAL_KEY = previous


@pytest.fixture
def key(monkeypatch):
    value = _new_key()
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", value)
    return value


def test_a_value_does_not_open_on_another_camera(key):
    sealed = encrypt_credentials("operator", SECRET, camera_id=7)

    assert decrypt_credentials(sealed, camera_id=7) == ("operator", SECRET)
    with pytest.raises(CredentialError) as excinfo:
        decrypt_credentials(sealed, camera_id=8)
    # The refusal says what happened without repeating the secret.
    assert "another camera" in str(excinfo.value)
    assert SECRET not in str(excinfo.value)


def test_a_value_states_which_camera_it_belongs_to(key):
    assert secret_box.credentials_are_bound(encrypt_credentials("op", SECRET, camera_id=3))
    assert not secret_box.credentials_are_bound(_legacy_blob("op", SECRET, key))


def test_a_legacy_value_still_opens_and_is_reported_unbound(key):
    legacy = _legacy_blob("operator", SECRET, key)

    assert decrypt_credentials(legacy, camera_id=12) == ("operator", SECRET)
    assert not secret_box.credentials_are_bound(legacy)


def _database(tmp_path, monkeypatch, key: str, rows: list[tuple]) -> str:
    """A migrated database holding the given cameras.

    Each row is (name, uri, credentials); credentials is a (username, password) pair, which is
    encrypted here under `key` and bound to the id the row was given, or a ready-made stored
    value when the test is about a value that is already on disk.
    """
    url = f"sqlite+aiosqlite:///{tmp_path / 'rotation.db'}"
    monkeypatch.setattr(settings, "DATABASE_URL", url)
    # The migration role is this same file. A test that migrates must not inherit the
    # ambient MIGRATION_DATABASE_URL: in the postgres job it is the Postgres test database,
    # so alembic migrated that one and this file stayed empty.
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", url)
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", key)
    config = Config("alembic.ini")
    config.set_main_option("script_location", "migrations")
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{tmp_path / 'rotation.db'}")
    with engine.begin() as conn:
        for name, uri, credentials in rows:
            camera_id = conn.execute(
                text(
                    "INSERT INTO cameras (name, source_type, source_uri, enabled_classes,"
                    " is_active, created_at) VALUES (:name, 'rtsp', :uri, '[]', 0, :now)"
                    " RETURNING id"
                ),
                {"name": name, "uri": uri, "now": "2026-12-24 19:00:00"},
            ).scalar_one()
            if isinstance(credentials, tuple):
                stored = encrypt_credentials(credentials[0], credentials[1], camera_id=camera_id)
            else:
                stored = credentials
            conn.execute(
                text("UPDATE cameras SET source_credentials_enc = :enc WHERE id = :id"),
                {"enc": stored, "id": camera_id},
            )
    engine.dispose()
    return url


def _stored(db_path) -> dict[str, str]:
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        rows = conn.execute(
            text("SELECT name, source_credentials_enc FROM cameras ORDER BY id")
        ).fetchall()
    engine.dispose()
    return {name: enc for name, enc in rows}


async def test_rotation_moves_every_row_to_the_new_key(tmp_path, monkeypatch):
    old_key, new_key = _new_key(), _new_key()
    _database(
        tmp_path,
        monkeypatch,
        old_key,
        [
            ("CAM-01", "rtsp://10.0.0.1/live", ("operator", SECRET)),
            ("CAM-02", "rtsp://10.0.0.2/live", ("operator", "Other-Secret")),
        ],
    )

    assert await rotate(old_key, new_key, dry_run=False) == 0

    settings.CAMERA_CREDENTIAL_KEY = new_key
    stored = _stored(tmp_path / "rotation.db")
    assert decrypt_credentials(stored["CAM-01"], camera_id=1) == ("operator", SECRET)
    assert decrypt_credentials(stored["CAM-02"], camera_id=2) == ("operator", "Other-Secret")
    # The new values are sealed to their row, not just to the key.
    assert all(secret_box.credentials_are_bound(value) for value in stored.values())


async def test_rotation_rebinds_legacy_values_under_the_same_key(tmp_path, monkeypatch):
    key = _new_key()
    legacy = _legacy_blob("operator", SECRET, key)
    _database(tmp_path, monkeypatch, key, [("CAM-01", "rtsp://10.0.0.1/live", legacy)])

    assert await rotate(key, key, dry_run=False) == 0

    stored = _stored(tmp_path / "rotation.db")["CAM-01"]
    assert secret_box.credentials_are_bound(stored)
    assert decrypt_credentials(stored, camera_id=1) == ("operator", SECRET)


async def test_a_row_that_cannot_be_opened_stops_the_whole_rotation(tmp_path, monkeypatch):
    old_key, new_key = _new_key(), _new_key()
    _database(
        tmp_path,
        monkeypatch,
        old_key,
        [
            ("CAM-01", "rtsp://10.0.0.1/live", ("operator", SECRET)),
            ("CAM-02", "rtsp://10.0.0.2/live", "v1:garbage"),
        ],
    )
    before = _stored(tmp_path / "rotation.db")

    assert await rotate(old_key, new_key, dry_run=True) == 1

    # Nothing written: a rotation that cannot open one row is not a partial rotation.
    assert _stored(tmp_path / "rotation.db") == before
    settings.CAMERA_CREDENTIAL_KEY = old_key
    assert decrypt_credentials(before["CAM-01"], camera_id=1) == ("operator", SECRET)


async def test_a_dry_run_rotates_nothing(tmp_path, monkeypatch):
    old_key, new_key = _new_key(), _new_key()
    _database(tmp_path, monkeypatch, old_key, [("CAM-01", "rtsp://10.0.0.1/live", ("op", SECRET))])
    before = _stored(tmp_path / "rotation.db")

    assert await rotate(old_key, new_key, dry_run=True) == 0

    assert _stored(tmp_path / "rotation.db") == before
