"""Test helpers for the parts every authenticated test needs.

A token with no session is refused by the product now, so a test that wants to act as a user
opens a session first, exactly as a login would.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import create_access_token
from app.db.models import User, UserSession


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
