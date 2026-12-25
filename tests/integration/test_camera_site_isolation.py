"""A camera write may not cross the site the account is confined to.

The audit that prompted this file: camera create and update validated that the site named
in the request *existed*, not that it was the account's own site. A supervisor on Site A
could therefore create a camera on Site B, or move one of their cameras to no site at all
and have it appear to every site in the installation.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.auth import hash_password
from app.db.models import Camera, Site, User
from tests.support import auth_headers


async def _bearer(db, user: User) -> dict[str, str]:
    return await auth_headers(db, user)


async def _account(db, name: str, role: str, site_id: int | None = None) -> User:
    user = User(
        username=name,
        role=role,
        site_id=site_id,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _site(db, name: str) -> Site:
    site = Site(name=name, kind="factory", location="Industrial zone")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


@pytest.fixture
async def sites(db_session):
    return {"a": await _site(db_session, "Site A"), "b": await _site(db_session, "Site B")}


async def test_create_on_another_site_is_refused(test_client, db_session, sites):
    supervisor = await _account(db_session, "iso-sup", "site_supervisor", sites["a"].id)
    response = await test_client.post(
        "/api/v1/cameras",
        headers=await _bearer(db_session, supervisor),
        json={
            "name": "Gate B",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.9:554/live",
            "enabled_classes": ["helmet"],
            "site_id": sites["b"].id,
        },
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Camera belongs to another site"
    cameras = (await db_session.execute(Camera.__table__.select())).all()
    assert cameras == []


async def test_create_without_a_site_is_bound_to_the_account_site(test_client, db_session, sites):
    supervisor = await _account(db_session, "iso-sup-2", "site_supervisor", sites["a"].id)
    response = await test_client.post(
        "/api/v1/cameras",
        headers=await _bearer(db_session, supervisor),
        json={
            "name": "Gate A",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.10:554/live",
            "enabled_classes": ["helmet"],
        },
    )
    assert response.status_code == 201
    assert response.json()["site_id"] == sites["a"].id


async def test_update_to_no_site_is_refused(test_client, db_session, sites):
    own_site = sites["a"].id
    supervisor = await _account(db_session, "iso-sup-3", "site_supervisor", sites["a"].id)
    created = await test_client.post(
        "/api/v1/cameras",
        headers=await _bearer(db_session, supervisor),
        json={
            "name": "Gate A",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.11:554/live",
            "enabled_classes": ["helmet"],
        },
    )
    assert created.status_code == 201
    camera_id = created.json()["id"]

    response = await test_client.put(
        f"/api/v1/cameras/{camera_id}",
        headers=await _bearer(db_session, supervisor),
        json={"site_id": None},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Camera belongs to another site"

    stored = (
        await db_session.execute(select(Camera.site_id).where(Camera.id == camera_id))
    ).scalar_one()
    assert stored == own_site


async def test_update_to_another_site_is_refused(test_client, db_session, sites):
    own_site = sites["a"].id
    supervisor = await _account(db_session, "iso-sup-4", "site_supervisor", sites["a"].id)
    created = await test_client.post(
        "/api/v1/cameras",
        headers=await _bearer(db_session, supervisor),
        json={
            "name": "Gate A",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.12:554/live",
            "enabled_classes": ["helmet"],
        },
    )
    camera_id = created.json()["id"]

    response = await test_client.put(
        f"/api/v1/cameras/{camera_id}",
        headers=await _bearer(db_session, supervisor),
        json={"site_id": sites["b"].id},
    )
    assert response.status_code == 403
    stored = (
        await db_session.execute(select(Camera.site_id).where(Camera.id == camera_id))
    ).scalar_one()
    assert stored == own_site


async def test_video_upload_naming_another_site_is_refused(test_client, db_session, sites):
    supervisor = await _account(db_session, "iso-sup-5", "site_supervisor", sites["a"].id)
    response = await test_client.post(
        "/api/v1/inference/video",
        headers=await _bearer(db_session, supervisor),
        data={"name": "Clip", "site_id": str(sites["b"].id)},
        files={"file": ("clip.mp4", b"not really a video", "video/mp4")},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Camera belongs to another site"


async def test_installation_admin_still_writes_any_site(test_client, db_session, sites):
    admin = await _account(db_session, "iso-admin", "platform_admin", None)
    response = await test_client.post(
        "/api/v1/cameras",
        headers=await _bearer(db_session, admin),
        json={
            "name": "Gate B",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.13:554/live",
            "enabled_classes": ["helmet"],
            "site_id": sites["b"].id,
        },
    )
    assert response.status_code == 201
    assert response.json()["site_id"] == sites["b"].id
