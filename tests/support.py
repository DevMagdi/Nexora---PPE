"""Test helpers for the parts every authenticated test needs.

A token with no session is refused by the product now, so a test that wants to act as a user
opens a session first, exactly as a login would.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import create_access_token
from app.db.models import User, UserSession


def login_with_second_factor(client, username: str, password: str):
    """Sign in the way a person does when the account needs an authenticator.

    A password-only login for an admin or supervisor answers with a seed and no session, so
    the helper confirms a code from that seed and returns the login response. Used by the
    sync TestClient suites that need a real signed-in session.
    """
    from app.core import totp as totp_codes
    from app.core.csrf import CSRF_COOKIE, CSRF_HEADER

    response = client.post("/api/v1/auth/login", data={"username": username, "password": password})
    body = response.json()
    if isinstance(body, dict) and body.get("totp_setup_required"):
        code = totp_codes.code_at(body["totp_secret"])
        enrolled = client.post(
            "/api/v1/auth/totp/enrol",
            json={"code": code},
            headers={CSRF_HEADER: client.cookies.get(CSRF_COOKIE, "")},
        )
        assert enrolled.status_code == 200, enrolled.text
    return response


def drop_session_cookies(client) -> None:
    """Sign a test client out without losing the CSRF cookie a real browser keeps."""
    for name in list(client.cookies.keys()):
        if name != "csrf_token":
            client.cookies.delete(name)


async def open_session(db: AsyncSession, user: User) -> str:
    """One signed-in device for a test account."""
    session = UserSession(id=str(uuid.uuid4()), user_id=user.id)
    db.add(session)
    await db.commit()
    return session.id


async def session_token(db: AsyncSession, user: User) -> str:
    """A raw access token that belongs to a real session."""
    session_id = await open_session(db, user)
    return create_access_token(
        str(user.id), token_version=user.token_version, session_id=session_id
    )


async def auth_headers(
    db: AsyncSession, user: User, *, token_type: str = "access"
) -> dict[str, str]:
    """Bearer headers for a real session."""
    session_id = await open_session(db, user)
    token = create_access_token(
        str(user.id),
        token_type=token_type,  # type: ignore[arg-type]
        token_version=user.token_version,
        session_id=session_id,
    )
    return {"Authorization": f"Bearer {token}"}


@contextmanager
def log_records(logger_name: str) -> Iterator[list[logging.LogRecord]]:
    """The records a named logger emits while the block runs.

    The application's loggers carry their own handler and do not propagate (app/core/logging.py),
    so pytest's caplog cannot see them: a handler on the logger itself can.
    """
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger(logger_name)
    handler = _Capture()
    logger.addHandler(handler)
    try:
        yield records
    finally:
        logger.removeHandler(handler)
