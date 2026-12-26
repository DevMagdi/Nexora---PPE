"""Reading one camera by id obeys the same scope as the camera list.

The audit that prompted this file: ``GET /cameras/{id}`` depended on ``get_current_user`` only
and compared ``user.site_id`` alone, so a portfolio owner (whose account has no site) read any
camera in the installation, and an auditor or contractor user - neither of whom holds
``view_live`` - read the live installation by id while the list refused them.
"""

from __future__ import annotations

from app.core.auth import hash_password
from app.db.models import Camera, Site, User
from tests.support import auth_headers


async def _site(db, name: str, portfolio: str) -> Site:
    site = Site(name=name, kind="factory", location="Industrial zone", portfolio=portfolio)
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _camera(db, site: Site, name: str) -> Camera:
    camera = Camera(
        name=name,
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    return camera


async def _account(db, name: str, role: str, **values) -> User:
    user = User(
        username=name,
        role=role,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
        **values,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def test_portfolio_owner_reads_its_own_camera_and_not_another_portfolio(
    test_client, db_session
):
    own_site = await _site(db_session, "Steel A", "north")
    other_site = await _site(db_session, "Steel B", "south")
    own = await _camera(db_session, own_site, "Own gate")
    other = await _camera(db_session, other_site, "Other gate")
    owner = await _account(db_session, "portfolio-north", "portfolio_owner", portfolio="north")
    headers = await auth_headers(db_session, owner)

    assert (await test_client.get(f"/api/v1/cameras/{own.id}", headers=headers)).status_code == 200
    assert (
        await test_client.get(f"/api/v1/cameras/{other.id}", headers=headers)
    ).status_code == 404

    listed = await test_client.get("/api/v1/cameras", headers=headers)
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [own.id]


async def test_auditor_and_contractor_user_are_refused_a_camera_by_id(test_client, db_session):
    site = await _site(db_session, "Steel C", "north")
    camera = await _camera(db_session, site, "Gate")
    auditor = await _account(db_session, "camera-auditor", "auditor", site_id=site.id)
    contractor = await _account(
        db_session,
        "camera-contractor",
        "contractor_user",
        site_id=site.id,
        zone="Line 1",
    )

    for account in (auditor, contractor):
        response = await test_client.get(
            f"/api/v1/cameras/{camera.id}", headers=await auth_headers(db_session, account)
        )
        assert response.status_code == 403, (account.role, response.text)


async def test_work_zone_missing_is_true_without_a_work_zone(test_client, db_session):
    """A camera whose only zones are ignore or restricted can never alert, and says so.

    ``zone_missing`` only answers "no zone at all", so the console could not tell this camera
    apart from a correctly configured one. The server now reports it.
    """
    from app.db.models import CameraZone

    site = await _site(db_session, "Steel D", "north")
    plain = await _camera(db_session, site, "No zones")
    ignored = await _camera(db_session, site, "Ignore only")
    restricted = await _camera(db_session, site, "Restricted only")
    working = await _camera(db_session, site, "Work zone")
    for camera, kind in (
        (ignored, "ignore"),
        (restricted, "restricted"),
        (working, "work"),
    ):
        db_session.add(
            CameraZone(
                camera_id=camera.id,
                name=f"{kind} zone",
                kind=kind,
                polygon=[[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
                is_enabled=True,
            )
        )
    await db_session.commit()

    response = await test_client.get("/api/v1/cameras")
    assert response.status_code == 200, response.text
    flags = {row["id"]: row["work_zone_missing"] for row in response.json()}
    assert flags == {
        plain.id: True,
        ignored.id: True,
        restricted.id: True,
        working.id: False,
    }

    one = await test_client.get(f"/api/v1/cameras/{working.id}")
    assert one.json()["work_zone_missing"] is False
