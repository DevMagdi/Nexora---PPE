"""The second factor, and one session per device.

Two behaviours are load-bearing here and both are about a stolen password or a shared
browser: an account that can arm a zone or change the vest colour cannot be opened with a
password alone, and a session cut from the list stops working on the next request while the
other devices keep working.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.core import totp
from app.core.auth import create_access_token, hash_password
from app.core.config import settings
from app.db.models import User, UserSession
from tests.support import drop_session_cookies


async def _account(db, name: str, role: str, password: str = "StrongPass!2026-Local") -> User:
    user = User(
        username=name,
        role=role,
        password_hash=hash_password(password),
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _login(client, username: str, password: str = "StrongPass!2026-Local", code=None):
    data = {"username": username, "password": password}
    if code is not None:
        data["totp_code"] = code
    return await client.post("/api/v1/auth/login", data=data)


def _current_code(user: User) -> str:
    from app.db.secret_box import decrypt_text

    return totp.code_at(decrypt_text(user.totp_secret_enc))


async def test_the_default_access_token_lifetime_is_one_hour():
    assert settings.ACCESS_TOKEN_EXPIRE_MINUTES == 60


async def test_an_admin_cannot_sign_in_with_a_password_alone(anon_client, db_session):
    admin = await _account(db_session, "totp-admin", "platform_admin")
    response = await _login(anon_client, admin.username)
    assert response.status_code == 200
    body = response.json()
    # No session: the response carries the seed to enrol with and nothing else.
    assert body["authenticated"] is False
    assert body["totp_setup_required"] is True
    assert body["totp_secret"]
    assert body["totp_provisioning_uri"].startswith("otpauth://totp/")
    assert "access_token" not in anon_client.cookies

    await db_session.refresh(admin)
    assert admin.totp_confirmed_at is None
    # The setup token must not open anything else.
    blocked = await anon_client.get("/api/v1/cameras")
    assert blocked.status_code == 401


async def test_enrolment_with_the_right_code_opens_a_session(anon_client, db_session):
    admin = await _account(db_session, "totp-admin-2", "platform_admin")
    await _login(anon_client, admin.username)
    await db_session.refresh(admin)

    wrong = await anon_client.post("/api/v1/auth/totp/enrol", json={"code": "000000"})
    assert wrong.status_code == 400

    enrolled = await anon_client.post(
        "/api/v1/auth/totp/enrol", json={"code": _current_code(admin)}
    )
    assert enrolled.status_code == 200, enrolled.text
    assert enrolled.json()["authenticated"] is True
    await db_session.refresh(admin)
    assert admin.totp_confirmed_at is not None

    listing = await anon_client.get("/api/v1/auth/sessions")
    assert listing.status_code == 200
    assert [row["current"] for row in listing.json()] == [True]


async def test_a_later_login_needs_the_code(anon_client, db_session):
    admin = await _account(db_session, "totp-admin-3", "platform_admin")
    await _login(anon_client, admin.username)
    await db_session.refresh(admin)
    # One code, held in a variable: recomputing it later can land in the next 30-second window,
    # which is a code the account has never seen and is allowed to work.
    enrolled_code = _current_code(admin)
    await anon_client.post("/api/v1/auth/totp/enrol", json={"code": enrolled_code})
    await db_session.refresh(admin)
    drop_session_cookies(anon_client)

    without = await _login(anon_client, admin.username)
    assert without.status_code == 401
    assert without.json()["detail"] == "Incorrect authentication code"

    # The same code cannot be replayed: the counter of the accepted code is remembered.
    replay = await _login(anon_client, admin.username, code=enrolled_code)
    assert replay.status_code == 401

    # The next step's code works.
    admin.totp_last_counter = None
    await db_session.commit()
    fresh = await _login(anon_client, admin.username, code=_current_code(admin))
    assert fresh.status_code == 200
    assert fresh.json()["authenticated"] is True


async def test_a_viewer_is_not_asked_for_a_second_factor(anon_client, db_session):
    viewer = await _account(db_session, "totp-viewer", "viewer")
    response = await _login(anon_client, viewer.username)
    assert response.status_code == 200
    assert response.json()["authenticated"] is True
    assert response.json()["totp_setup_required"] is False


async def test_revoking_one_session_does_not_touch_the_other(anon_client, db_session):
    viewer = await _account(db_session, "session-viewer", "viewer")

    first = await _login(anon_client, viewer.username)
    assert first.status_code == 200
    first_cookies = dict(anon_client.cookies)
    drop_session_cookies(anon_client)

    second = await _login(anon_client, viewer.username)
    assert second.status_code == 200
    second_cookies = dict(anon_client.cookies)

    listing = await anon_client.get("/api/v1/auth/sessions")
    assert listing.status_code == 200
    sessions = listing.json()
    assert len(sessions) == 2
    current = next(row for row in sessions if row["current"])
    other = next(row for row in sessions if not row["current"])

    revoked = await anon_client.delete(f"/api/v1/auth/sessions/{other['id']}")
    assert revoked.status_code == 204

    # The device that was cut is refused on its next request; the one still signed in is not.
    drop_session_cookies(anon_client)
    anon_client.cookies.update(first_cookies)
    assert (await anon_client.get("/api/v1/auth/me")).status_code == 401

    drop_session_cookies(anon_client)
    anon_client.cookies.update(second_cookies)
    assert (await anon_client.get("/api/v1/auth/me")).status_code == 200
    assert current["id"]


async def test_a_session_belonging_to_someone_else_is_not_found(anon_client, db_session):
    owner = await _account(db_session, "session-owner", "viewer")
    stranger = await _account(db_session, "session-stranger", "viewer")
    await _login(anon_client, owner.username)
    owner_session = (await anon_client.get("/api/v1/auth/sessions")).json()[0]

    drop_session_cookies(anon_client)
    await _login(anon_client, stranger.username)
    response = await anon_client.delete(f"/api/v1/auth/sessions/{owner_session['id']}")
    assert response.status_code == 404

    await db_session.rollback()
    row = await db_session.get(UserSession, owner_session["id"])
    assert row is not None and row.revoked_at is None


async def test_a_token_for_a_revoked_session_is_refused(anon_client, db_session):
    viewer = await _account(db_session, "session-token", "viewer")
    await _login(anon_client, viewer.username)
    session_id = (await anon_client.get("/api/v1/auth/sessions")).json()[0]["id"]

    row = await db_session.get(UserSession, session_id)
    row.revoked_at = datetime.now(UTC).replace(tzinfo=None)
    await db_session.commit()

    drop_session_cookies(anon_client)
    token = create_access_token(
        str(viewer.id),
        token_version=viewer.token_version,
        session_id=session_id,
    )
    anon_client.headers["Authorization"] = f"Bearer {token}"
    assert (await anon_client.get("/api/v1/auth/me")).status_code == 401


async def test_logout_signs_out_only_this_device(anon_client, db_session):
    viewer = await _account(db_session, "session-logout", "viewer")
    await _login(anon_client, viewer.username)
    first_cookies = dict(anon_client.cookies)
    drop_session_cookies(anon_client)
    await _login(anon_client, viewer.username)

    assert (await anon_client.post("/api/v1/auth/logout")).status_code == 204

    drop_session_cookies(anon_client)
    anon_client.cookies.update(first_cookies)
    assert (await anon_client.get("/api/v1/auth/me")).status_code == 200


async def test_the_enrolment_token_belongs_to_a_session_of_its_own_kind(anon_client, db_session):
    """There is no token in the product that skips the session check.

    The enrolment token names a short-lived session of its own kind: the enrolment route
    accepts it, every other route refuses it, and a successful enrolment spends it.
    """
    from app.db.models import UserSession

    admin = await _account(db_session, "totp-setup-session", "platform_admin")
    await _login(anon_client, admin.username)
    await db_session.refresh(admin)

    rows = (
        await db_session.execute(
            UserSession.__table__.select().where(UserSession.user_id == admin.id)
        )
    ).all()
    assert len(rows) == 1
    setup_row = rows[0]
    assert setup_row.kind == "totp_setup"
    assert setup_row.expires_at is not None

    setup_token = anon_client.cookies.get("totp_setup")
    assert setup_token

    refused = await anon_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {setup_token}"}
    )
    assert refused.status_code == 401

    enrolled = await anon_client.post(
        "/api/v1/auth/totp/enrol", json={"code": _current_code(admin)}
    )
    assert enrolled.status_code == 200, enrolled.text

    spent = await anon_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {setup_token}"}
    )
    assert spent.status_code == 401

    await db_session.rollback()
    row = await db_session.get(UserSession, setup_row.id)
    assert row is not None and row.revoked_at is not None


async def test_an_expired_setup_session_cannot_enrol(anon_client, db_session):
    from datetime import timedelta

    from app.db.models import UserSession, utc_now

    admin = await _account(db_session, "totp-setup-expired", "platform_admin")
    await _login(anon_client, admin.username)
    await db_session.refresh(admin)

    row = (
        await db_session.execute(
            UserSession.__table__.select().where(UserSession.user_id == admin.id)
        )
    ).all()[0]
    stored = await db_session.get(UserSession, row.id)
    stored.expires_at = utc_now() - timedelta(minutes=1)
    await db_session.commit()

    response = await anon_client.post(
        "/api/v1/auth/totp/enrol", json={"code": _current_code(admin)}
    )
    assert response.status_code == 401
