"""Camera credentials must not be readable from the database.

A password used to live in clear inside `cameras.source_uri`, so a dump, a backup or a
copy of the database file handed it over. It now sits in one AES-GCM value keyed from the
environment, and the URI in the row carries no userinfo at all.
"""

from __future__ import annotations

import base64
import secrets

import pytest

from app.camera.source_security import merge_uri_credentials, split_uri_credentials
from app.core.config import settings
from app.db.secret_box import CredentialError, decrypt_credentials, encrypt_credentials

SECRET = "Sup3r-Secret-Camera-Pass"


@pytest.fixture
def key(monkeypatch):
    value = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", value)
    return value


def test_the_encrypted_value_does_not_contain_the_password(key):
    encrypted = encrypt_credentials("operator", SECRET, camera_id=7)

    assert SECRET not in encrypted
    assert "operator" not in encrypted
    assert encrypted.startswith("v2:")
    assert decrypt_credentials(encrypted, camera_id=7) == ("operator", SECRET)


def test_each_value_uses_a_fresh_nonce(key):
    first = encrypt_credentials("operator", SECRET, camera_id=7)
    second = encrypt_credentials("operator", SECRET, camera_id=7)

    assert first != second
    assert (
        decrypt_credentials(first, camera_id=7)
        == decrypt_credentials(second, camera_id=7)
        == ("operator", SECRET)
    )


def test_a_different_key_cannot_decrypt_and_says_nothing_useful(key, monkeypatch):
    encrypted = encrypt_credentials("operator", SECRET, camera_id=7)
    monkeypatch.setattr(
        settings,
        "CAMERA_CREDENTIAL_KEY",
        base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="),
    )

    with pytest.raises(CredentialError) as excinfo:
        decrypt_credentials(encrypted, camera_id=7)

    assert SECRET not in str(excinfo.value)


def test_a_missing_key_fails_closed_with_a_clear_message(monkeypatch):
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", "")

    with pytest.raises(CredentialError, match="CAMERA_CREDENTIAL_KEY"):
        encrypt_credentials("operator", SECRET, camera_id=7)


def test_tampered_or_truncated_values_are_rejected(key):
    encrypted = encrypt_credentials("operator", SECRET, camera_id=7)

    with pytest.raises(CredentialError):
        decrypt_credentials(encrypted[:-4], camera_id=7)
    with pytest.raises(CredentialError):
        decrypt_credentials("v1:not-base64-@@@", camera_id=7)


def test_the_stored_uri_keeps_no_userinfo_and_the_merge_restores_it():
    uri = f"rtsp://operator:{SECRET}@192.168.10.20:554/live"

    clean, username, password = split_uri_credentials(uri)

    assert clean == "rtsp://192.168.10.20:554/live"
    assert SECRET not in clean
    assert (username, password) == ("operator", SECRET)
    assert merge_uri_credentials(clean, username, password) == uri


def test_an_encoded_password_survives_the_round_trip():
    uri = "rtsp://operator:p%40ss%2Fword@camera.test/live"

    clean, username, password = split_uri_credentials(uri)

    assert password == "p@ss/word"
    assert SECRET not in clean
    assert "p@ss" not in clean
    assert merge_uri_credentials(clean, username, password) == uri
