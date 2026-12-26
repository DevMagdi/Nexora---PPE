from __future__ import annotations

import secrets

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def _production_values() -> dict[str, str]:
    return {
        "APP_ENV": "prod",
        "JWT_SECRET": secrets.token_urlsafe(48),
        "BOOTSTRAP_PASSWORD": "StrongPass!2026-FirstRun",
        "BACKUP_ENCRYPTION_KEY": secrets.token_urlsafe(32),
        "CAMERA_CREDENTIAL_KEY": secrets.token_urlsafe(32),
        "AUDIT_CHAIN_KEY": secrets.token_urlsafe(32),
        "CORS_ORIGINS": "https://nexora.example",
        "ALLOWED_HOSTS": "nexora.example",
        "ALLOWED_RTSP_PREFIXES": "rtsp://192.168.10.,rtsp://10.10.0.",
        "ALLOWED_VIDEO_DIR": "/var/nexora/videos",
        "BACKUP_DIR": "/var/nexora/backups",
    }


def test_valid_production_configuration():
    settings = Settings(_env_file=None, **_production_values())
    assert settings.ACCESS_TOKEN_EXPIRE_MINUTES == 60
    assert settings.cors_origins == ["https://nexora.example"]
    assert settings.allowed_hosts == ["nexora.example"]


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("CORS_ORIGINS", "*", "CORS_ORIGINS"),
        ("CORS_ORIGINS", "https://*.nexora.example", "CORS_ORIGINS"),
        ("ALLOWED_HOSTS", "*", "ALLOWED_HOSTS"),
        ("ALLOWED_HOSTS", "*.nexora.example", "ALLOWED_HOSTS"),
        ("ALLOWED_HOSTS", "https://nexora.example", "ALLOWED_HOSTS"),
        ("CORS_ORIGINS", "https://nexora.example:bad", "CORS origin"),
        ("ALLOWED_RTSP_PREFIXES", "rtsp://192.168.*", "ALLOWED_RTSP_PREFIXES"),
        ("ALLOWED_RTSP_PREFIXES", "rtsp://192.168.10.:bad", "ALLOWED_RTSP_PREFIXES"),
        ("ALLOWED_RTSP_PREFIXES", "", "ALLOWED_RTSP_PREFIXES"),
        ("ALLOWED_VIDEO_DIR", "", "ALLOWED_VIDEO_DIR"),
        ("ALLOWED_VIDEO_DIR", "/", "filesystem root"),
        ("ACCESS_TOKEN_EXPIRE_MINUTES", "1440", "between 60 and 480"),
        ("DB_SQL_ECHO", "true", "DB_SQL_ECHO"),
        ("BOOTSTRAP_PASSWORD", "admin123", "BOOTSTRAP_PASSWORD"),
    ],
)
def test_production_rejects_unsafe_settings(key: str, value: str, message: str):
    values = _production_values()
    values[key] = value
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None, **values)


def test_production_names_every_missing_secret_in_one_message():
    """One refusal, every missing name, and the chain key's consequence inside it."""
    values = _production_values()
    values.pop("AUDIT_CHAIN_KEY")
    values.pop("JWT_SECRET")
    with pytest.raises(ValidationError) as raised:
        Settings(_env_file=None, **values)

    message = str(raised.value)
    assert "requires explicitly configured secrets" in message
    assert "JWT_SECRET" in message and "AUDIT_CHAIN_KEY" in message
    # The chain key is not just another name: the message says what breaks, and when.
    assert "rotation" in message and "fail verification" in message

    values = _production_values()
    values.pop("BOOTSTRAP_PASSWORD")
    with pytest.raises(ValidationError, match="explicitly configured secrets"):
        Settings(_env_file=None, **values)


def test_production_rejects_http_origin_and_weak_backup_key():
    values = _production_values()
    values["CORS_ORIGINS"] = "http://nexora.example"
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)

    values = _production_values()
    values["BACKUP_ENCRYPTION_KEY"] = "not-a-32-byte-key"
    with pytest.raises(ValidationError, match="BACKUP_ENCRYPTION_KEY"):
        Settings(_env_file=None, **values)


def test_a_real_random_key_is_never_mistaken_for_a_placeholder():
    """The placeholder check must not refuse a genuine secret.

    It used to match short tokens anywhere inside the value, and a base64 key of 43
    characters contains "xxx" about once in 900 generated keys, so a customer's real
    key could stop a production start.
    """
    import secrets

    from app.core.config import looks_like_placeholder

    for _ in range(2000):
        assert looks_like_placeholder(secrets.token_urlsafe(32)) is False
    # Human placeholders are still refused.
    assert looks_like_placeholder("changeme-please") is True
    assert looks_like_placeholder("xxx") is True
    assert looks_like_placeholder("xxx-key") is True
    assert looks_like_placeholder("admin") is True
    # And a key that merely starts with those letters is a key, not a placeholder.
    assert looks_like_placeholder("xxxy7Qk9mQ2vT4rL8sN1bC6dF0gH3jK5pW") is False


def test_a_genuine_production_key_containing_a_short_token_still_starts():
    """A real key that happens to contain "xxx" must boot production, not be refused.

    This is the customer-facing half of the flake: the same substring rule that made a
    test fail once in twenty runs would have stopped a site from starting at all.
    """
    import base64

    values = _production_values()
    values["BACKUP_ENCRYPTION_KEY"] = base64.urlsafe_b64encode(b"xxx" + b"K" * 29).decode()
    values["CAMERA_CREDENTIAL_KEY"] = base64.urlsafe_b64encode(b"todo" + b"Q" * 28).decode()
    settings = Settings(_env_file=None, **values)
    assert settings.BACKUP_ENCRYPTION_KEY.startswith("eHh4")
    assert settings.CAMERA_CREDENTIAL_KEY

    # The same keys written the way a person writes a placeholder are still refused.
    refused = _production_values()
    refused["BACKUP_ENCRYPTION_KEY"] = "xxx-backup-key"
    with pytest.raises(ValidationError, match="BACKUP_ENCRYPTION_KEY"):
        Settings(_env_file=None, **refused)


def test_production_refuses_a_database_that_dies_with_its_container():
    """A compose install keeps its database in `db`; a SQLite URL keeps it in the app container.

    The installer shipped the template's SQLite URL in .env for a while, so this is not a
    hypothetical: a site would have run on a file that docker deletes on recreation.
    """
    from app.db.session import SqliteInProduction, production_database_refusal

    message = production_database_refusal(
        "prod", "sqlite+aiosqlite:///./ppe_detection.db", allow_sqlite=False
    )
    assert message is not None
    assert "PostgreSQL" in message
    assert "ALLOW_SQLITE_IN_PRODUCTION" in message
    assert "ppe_detection.db" in message

    # Postgres, development, and the deliberate override are all allowed.
    assert production_database_refusal("prod", "postgresql+asyncpg://u@db:5432/x", False) is None
    assert production_database_refusal("dev", "sqlite+aiosqlite:///./x.db", False) is None
    assert production_database_refusal("prod", "sqlite+aiosqlite:///./x.db", True) is None

    import app.db.session as session

    # The suite names its own database in the environment, so a Settings built here inherits it:
    # say which database this test is about, both URLs, instead of taking the suite's.
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "")
    original = session.settings
    try:
        session.settings = Settings(
            _env_file=None,
            **_production_values(),
            DATABASE_URL="sqlite+aiosqlite:///./ppe_detection.db",
        )
        with pytest.raises(SqliteInProduction, match="SQLite database"):
            session.assert_production_database()

        session.settings = Settings(
            _env_file=None,
            **_production_values(),
            DATABASE_URL="sqlite+aiosqlite:///./ppe_detection.db",
            ALLOW_SQLITE_IN_PRODUCTION=True,
        )
        session.assert_production_database()  # the deliberate override is honoured

        session.settings = Settings(
            _env_file=None,
            **_production_values(),
            DATABASE_URL="postgresql+asyncpg://nexora:secret@db:5432/ppe_detection",
            MIGRATION_DATABASE_URL="postgresql+asyncpg://nexora:secret@db:5432/ppe_detection",
        )
        session.assert_production_database()
    finally:
        session.settings = original
        monkeypatch.undo()


def test_the_startup_runs_the_refusal_before_it_touches_the_database():
    """The refusal is only worth anything if the application's own startup calls it.

    That call is the line a later edit drops without any test noticing, so it is pinned here,
    in the job that fails when it goes missing.
    """
    import inspect

    from app.main import lifespan

    source = inspect.getsource(lifespan)
    assert "assert_production_database()" in source
    assert source.index("assert_production_database()") < source.index("upgrade_database")


def test_production_refuses_a_per_process_audit_chain_key():
    """Without AUDIT_CHAIN_KEY the chain key is random per process, or borrowed from JWT.

    Every restart would reseal with a new key and the previous process's trail would fail
    verification at its first sealed row - the false alarm the verifier now describes, and this
    is the check that stops a deployment from reaching it.
    """
    values = _production_values()
    del values["AUDIT_CHAIN_KEY"]
    with pytest.raises(ValidationError) as raised:
        Settings(_env_file=None, **values)
    assert "AUDIT_CHAIN_KEY" in str(raised.value)
    assert "restart" in str(raised.value) or "rotation" in str(raised.value)


def test_production_accepts_an_explicit_audit_chain_key():
    values = _production_values()
    values["AUDIT_CHAIN_KEY"] = secrets.token_urlsafe(32)
    settings = Settings(_env_file=None, **values)
    assert settings.AUDIT_CHAIN_KEY


def test_development_keeps_the_ephemeral_chain_key():
    settings = Settings(_env_file=None, APP_ENV="dev")
    assert settings.AUDIT_CHAIN_KEY == ""


def test_production_refuses_a_chain_key_borrowed_from_the_jwt_secret():
    """JWT_SECRET set and AUDIT_CHAIN_KEY unset is the rotation trap, and it is refused.

    The trail would be keyed to the session secret, so the day that secret is rotated every
    stored row stops verifying - with no warning at the rotation and no way afterwards to tell
    a broken chain from a tampered one.
    """
    values = _production_values()
    values.pop("AUDIT_CHAIN_KEY", None)
    with pytest.raises(ValidationError) as raised:
        Settings(_env_file=None, **values)
    assert "AUDIT_CHAIN_KEY" in str(raised.value)
    assert "rotation" in str(raised.value)


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_chain_key_is_missing_not_present(value):
    """Blank and whitespace-only values both count as missing, not configured."""
    values = _production_values()
    values["AUDIT_CHAIN_KEY"] = value
    with pytest.raises(ValidationError) as raised:
        Settings(_env_file=None, **values)

    message = str(raised.value)
    assert "AUDIT_CHAIN_KEY" in message
    assert "requires explicitly configured secrets" in message


def test_a_placeholder_chain_key_is_refused_like_the_other_secrets():
    """A guessable chain key seals a trail anybody can forge, so it is refused by name."""
    values = _production_values()
    values["AUDIT_CHAIN_KEY"] = "changeme"
    with pytest.raises(ValidationError, match="AUDIT_CHAIN_KEY looks like a placeholder"):
        Settings(_env_file=None, **values)
