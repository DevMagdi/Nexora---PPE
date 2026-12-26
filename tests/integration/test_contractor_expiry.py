"""A contractor account carries an end date, and the end date is enforced at sign-in."""

from __future__ import annotations

from datetime import timedelta

from app.core.auth import hash_password
from app.db.models import Camera, CameraZone, Site, User, utc_now
from tests.support import auth_headers


async def _site(db) -> Site:
    site = Site(name="Contractor plant", kind="factory", location="Industrial zone")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _zone(db, site: Site, name: str = "Line 1") -> None:
    camera = Camera(
        name="Zone camera",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    db.add(
        CameraZone(camera_id=camera.id, name=name, kind="work", polygon=[[0, 0], [1, 0], [1, 1]])
    )
    await db.commit()


async def test_a_contractor_cannot_be_created_without_an_end_date(test_client, db_session):
    site = await _site(db_session)
    await _zone(db_session, site)
    response = await test_client.post(
        "/api/v1/auth/users",
        json={
            "username": "contractor-no-end",
            "role": "contractor_user",
            "site_id": site.id,
            "zone": "Line 1",
        },
    )
    assert response.status_code == 422, response.text
    assert "end date" in response.json()["detail"]


async def test_an_already_expired_account_is_refused_at_login_and_at_me(
    anon_client, test_client, db_session
):
    site = await _site(db_session)
    expired = User(
        username="contractor-expired",
        role="contractor_user",
        site_id=site.id,
        zone="Line 1",
        access_expires_at=utc_now() - timedelta(minutes=1),
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db_session.add(expired)
    await db_session.commit()
    await db_session.refresh(expired)

    login = await anon_client.post(
        "/api/v1/auth/login",
        data={"username": "contractor-expired", "password": "StrongPass!2026-Local"},
    )
    assert login.status_code == 401, login.text
    assert login.json()["detail"] == "This account has expired"

    me = await test_client.get("/api/v1/auth/me", headers=await auth_headers(db_session, expired))
    assert me.status_code == 401
