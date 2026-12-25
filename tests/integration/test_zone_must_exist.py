"""An account confined to a zone that does not exist is an account that can see nothing.

The check used to be "the zone is not blank", which passes any string. The account then signs
in, every query denies it everything by the zone rule, and the screen says "nothing to do" -
which is exactly the silent empty screen the zone-requiring rule was written to end. The zone
has to be a name a camera on the site actually carries.
"""

from __future__ import annotations

from app.core.auth import hash_password
from app.db.models import Camera, CameraZone, Site, User
from tests.support import auth_headers


async def _fixture(db):
    site = Site(name="مصنع المناطق", kind="factory", location="المنطقة الصناعية")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    camera = Camera(
        name="CAM-ZONES",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.80/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    db.add(CameraZone(camera_id=camera.id, name="خط التعبئة", kind="work", polygon=[[0, 0]]))
    admin = User(
        username="zone-admin",
        role="site_admin",
        site_id=site.id,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(admin)
    await db.commit()
    await db.refresh(admin)
    return site, admin


async def test_a_zone_the_cameras_do_not_carry_is_refused(test_client, db_session):
    site, admin = await _fixture(db_session)
    headers = await auth_headers(db_session, admin)

    refused = await test_client.post(
        "/api/v1/auth/users",
        json={
            "username": "officer-typo",
            "role": "hse_officer",
            "site_id": site.id,
            "zone": "خط التعبئه",
        },
        headers=headers,
    )
    assert refused.status_code == 422, refused.text
    # The refusal names what the site actually has, so the person can fix it without guessing.
    assert "خط التعبئة" in refused.json()["detail"]

    accepted = await test_client.post(
        "/api/v1/auth/users",
        json={
            "username": "officer-real",
            "role": "hse_officer",
            "site_id": site.id,
            "zone": "خط التعبئة",
        },
        headers=headers,
    )
    assert accepted.status_code in (200, 201), accepted.text


async def test_moving_an_account_to_a_zone_that_does_not_exist_is_refused(test_client, db_session):
    site, admin = await _fixture(db_session)
    headers = await auth_headers(db_session, admin)
    created = await test_client.post(
        "/api/v1/auth/users",
        json={
            "username": "officer-move",
            "role": "hse_officer",
            "site_id": site.id,
            "zone": "خط التعبئة",
        },
        headers=headers,
    )
    assert created.status_code in (200, 201), created.text
    user_id = created.json()["id"]

    refused = await test_client.patch(
        f"/api/v1/auth/users/{user_id}", json={"zone": "منطقة ليست موجودة"}, headers=headers
    )
    assert refused.status_code == 422, refused.text
