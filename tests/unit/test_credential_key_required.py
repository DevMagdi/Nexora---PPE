"""A new install must be told which setting it is missing, not fail at the login form.

The TOTP seed an administrator enrols at first sign-in is stored with the same key as the
camera credentials, and `.env.example` ships that key empty. The install came up, and the
bootstrap administrator's first sign-in died with a 500 in `encrypt_text` - a traceback in a
place nobody looks, on the screen that decides whether the product works at all.
"""

from __future__ import annotations

import base64

import pytest

from app.core.config import settings
from app.db import secret_box


def test_outside_dev_the_guard_refuses_and_names_the_setting(monkeypatch):
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", "")
    monkeypatch.setattr(settings, "APP_ENV", "prod")

    with pytest.raises(RuntimeError) as raised:
        secret_box.ensure_secret_encryption_key()

    message = str(raised.value)
    assert "CAMERA_CREDENTIAL_KEY" in message
    # What it protects, because that is what tells an operator it is not a camera-only setting.
    assert "TOTP" in message
    assert "camera credentials" in message
    # And how to make one, so the message is an instruction rather than a complaint.
    assert "urlsafe_b64encode" in message


def test_the_guard_accepts_a_real_key(monkeypatch):
    monkeypatch.setattr(
        settings, "CAMERA_CREDENTIAL_KEY", base64.urlsafe_b64encode(b"k" * 32).decode()
    )

    secret_box.ensure_secret_encryption_key()  # must not raise


def test_in_dev_it_warns_and_a_trial_install_still_comes_up(monkeypatch, caplog):
    """A trial install must come up: dev gets the warning, not the refusal."""
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", "")
    monkeypatch.setattr(settings, "APP_ENV", "dev")

    secret_box.ensure_secret_encryption_key()  # must not raise

    warnings = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert any("CAMERA_CREDENTIAL_KEY" in message and "TOTP" in message for message in warnings)


async def test_startup_refuses_before_it_serves_a_broken_install(monkeypatch):
    """The refusal is wired into startup, not only available as a function."""
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", "")
    monkeypatch.setattr(settings, "APP_ENV", "prod")
    # Startup checks the database's location before anything else; this test is about the key.
    monkeypatch.setattr(settings, "ALLOW_SQLITE_IN_PRODUCTION", True)

    from app.main import create_app, lifespan

    app = create_app()
    with pytest.raises(RuntimeError) as raised:
        async with lifespan(app):
            pass

    assert "CAMERA_CREDENTIAL_KEY" in str(raised.value)
