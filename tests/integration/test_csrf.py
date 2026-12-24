"""Every write has to carry the double-submit token.

The session cookie is SameSite=Strict, but that is a browser behaviour, not a check the
server performs. These tests prove the server itself refuses a write that does not echo the
token, that the refusal happens before authentication, and that signing in hands the page a
token to use.
"""

from __future__ import annotations

from app.core.csrf import CSRF_COOKIE, CSRF_HEADER


async def test_a_write_without_the_header_is_refused(anon_client):
    response = await anon_client.post("/api/v1/auth/logout", headers={CSRF_HEADER: ""})
    assert response.status_code == 403
    assert response.json()["detail"] == "CSRF token missing or invalid"


async def test_a_write_without_the_cookie_is_refused(anon_client):
    anon_client.cookies.delete(CSRF_COOKIE)
    response = await anon_client.post("/api/v1/auth/logout")
    assert response.status_code == 403


async def test_a_header_that_does_not_match_the_cookie_is_refused(anon_client):
    response = await anon_client.post(
        "/api/v1/auth/logout", headers={CSRF_HEADER: "a-different-token"}
    )
    assert response.status_code == 403


async def test_the_refusal_comes_before_authentication(anon_client):
    """An unauthenticated write with no token is a CSRF failure, not a 401."""
    response = await anon_client.delete("/api/v1/cameras/1", headers={CSRF_HEADER: ""})
    assert response.status_code == 403


async def test_reading_never_needs_the_token(anon_client):
    response = await anon_client.get("/api/v1/cameras", headers={CSRF_HEADER: ""})
    assert response.status_code == 401  # unauthenticated, but not a CSRF refusal


async def test_signing_in_hands_the_page_a_token(anon_client, db_session):
    """The sign-in request is exempt (the browser has no page to read a token from yet), and
    its response is what gives the page one to use afterwards."""
    from app.core.auth import hash_password
    from app.db.models import User

    user = User(
        username="csrf-viewer",
        password_hash=hash_password("StrongPass!2026-Local"),
        role="viewer",
        is_active=True,
        must_change_password=False,
    )
    db_session.add(user)
    await db_session.commit()

    anon_client.cookies.delete(CSRF_COOKIE)
    response = await anon_client.post(
        "/api/v1/auth/login",
        data={"username": user.username, "password": "StrongPass!2026-Local"},
        headers={CSRF_HEADER: ""},
    )
    assert response.status_code == 200
    issued = [
        cookie for cookie in response.headers.get_list("set-cookie") if "csrf_token=" in cookie
    ]
    assert issued, "signing in must hand the page a CSRF token"
    assert "httponly" not in issued[0].lower(), "the page has to be able to read it"


async def test_a_write_with_the_pair_is_not_refused_for_csrf(anon_client):
    """With the pair in place the request reaches authentication, which answers 401."""
    response = await anon_client.post("/api/v1/auth/logout")
    assert response.status_code == 401
