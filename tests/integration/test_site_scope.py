from __future__ import annotations

import csv
import io

import pytest

from app.core.auth import hash_password, media_cookie_name
from app.core.config import settings
from app.db.models import Camera, Site, User, Violation, utc_now
from tests.support import auth_headers


async def _bearer(db, user: User) -> dict[str, str]:
    return await auth_headers(db, user)


async def _media_bearer(db, user: User) -> dict[str, str]:
    return await auth_headers(db, user, token_type="media")


async def _account(
    db, name: str, role: str, site_id: int | None = None, zone: str | None = None
) -> User:
    user = User(
        username=name,
        role=role,
        site_id=site_id,
        zone=zone,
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


async def _camera(db, name: str, site_id: int) -> Camera:
    camera = Camera(
        name=name,
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site_id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    return camera


async def _violation(
    db, camera: Camera, frame_path: str | None = None, zone: str | None = None
) -> Violation:
    violation = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        confidence=0.91,
        timestamp=utc_now(),
        frame_path=frame_path,
        zone=zone,
    )
    db.add(violation)
    await db.commit()
    await db.refresh(violation)
    return violation


@pytest.fixture
async def two_sites(db_session):
    site_a = await _site(db_session, "Site A")
    site_b = await _site(db_session, "Site B")
    camera_a = await _camera(db_session, "Gate A", site_a.id)
    camera_b = await _camera(db_session, "Gate B", site_b.id)
    # Both rows sit in the zone the confined accounts below are assigned to: zone scope is
    # enforced on the row's own zone, so a fixture without one is outside every zone.
    violation_a = await _violation(
        db_session, camera_a, f"camera_{camera_a.id}/a.jpg", zone="خط التعبئة"
    )
    violation_b = await _violation(
        db_session, camera_b, f"camera_{camera_b.id}/b.jpg", zone="خط التعبئة"
    )
    return {
        "site_a": site_a,
        "site_b": site_b,
        "camera_a": camera_a,
        "camera_b": camera_b,
        "violation_a": violation_a,
        "violation_b": violation_b,
    }


async def test_scoped_viewer_gets_404_for_another_site_violation(
    test_client, db_session, two_sites
):
    viewer = await _account(
        db_session, "site-a-viewer", "contractor_user", two_sites["site_a"].id, "خط التعبئة"
    )
    headers = await _bearer(db_session, viewer)

    own = await test_client.get(
        f"/api/v1/violations/{two_sites['violation_a'].id}", headers=headers
    )
    assert own.status_code == 200

    foreign = await test_client.get(
        f"/api/v1/violations/{two_sites['violation_b'].id}", headers=headers
    )
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Violation not found"


async def test_scoped_supervisor_cannot_resolve_another_site_violation(
    test_client, db_session, two_sites
):
    supervisor = await _account(
        db_session, "site-a-supervisor", "site_supervisor", two_sites["site_a"].id
    )
    headers = await _bearer(db_session, supervisor)

    own = await test_client.post(
        f"/api/v1/violations/{two_sites['violation_a'].id}/resolve",
        json={"action": "تم إبلاغ المشرف وارتدى العامل الخوذة"},
        headers=headers,
    )
    assert own.status_code == 200

    foreign = await test_client.post(
        f"/api/v1/violations/{two_sites['violation_b'].id}/resolve",
        json={"action": "تم إبلاغ المشرف وارتدى العامل الخوذة"},
        headers=headers,
    )
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Violation not found"


async def test_scoped_viewer_lists_and_exports_only_its_own_site(
    test_client, db_session, two_sites
):
    # An HSE manager reads the record and may export: the two things this test needs from the
    # account it then proves is confined to its own site.
    viewer = await _account(db_session, "site-a-lister", "hse_manager", two_sites["site_a"].id)
    headers = await _bearer(db_session, viewer)

    listing = await test_client.get("/api/v1/violations", headers=headers)
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 1
    assert [item["id"] for item in body["items"]] == [two_sites["violation_a"].id]

    # Asking for another site explicitly must not widen the scope.
    filtered = await test_client.get(
        f"/api/v1/violations?site_id={two_sites['site_b'].id}", headers=headers
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 0

    # The export is rate-limited per account; a suite that exports often needs a clean window.
    from app.core.rate_limit import heavy_limiter

    await heavy_limiter("violations.export", 10).reset()
    exported = await test_client.get("/api/v1/violations/export", headers=headers)
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert [row["id"] for row in rows] == [str(two_sites["violation_a"].id)]


async def test_evidence_image_follows_the_same_site_scope(
    test_client, db_session, two_sites, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "FRAMES_DIR", str(tmp_path))
    for key in ("camera_a", "camera_b"):
        frame_dir = tmp_path / f"camera_{two_sites[key].id}"
        frame_dir.mkdir(parents=True, exist_ok=True)
        (frame_dir / "a.jpg").write_bytes(b"\xff\xd8\xff\xd9")
        (frame_dir / "b.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    viewer = await _account(
        db_session, "site-a-media", "contractor_user", two_sites["site_a"].id, "خط التعبئة"
    )
    headers = await _media_bearer(db_session, viewer)
    # The shared client carries the administrator's media cookie, which would win over
    # the bearer media token this test needs to authenticate as the scoped viewer.
    test_client.cookies.delete(media_cookie_name())

    own = await test_client.get(f"/frames/camera_{two_sites['camera_a'].id}/a.jpg", headers=headers)
    assert own.status_code == 200
    assert own.headers["content-type"] == "image/jpeg"

    foreign = await test_client.get(
        f"/frames/camera_{two_sites['camera_b'].id}/b.jpg", headers=headers
    )
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Frame not found"


async def test_unscoped_admin_still_sees_every_site(test_client, db_session, two_sites):
    admin = await _account(db_session, "global-admin", "platform_admin", None)
    headers = await _bearer(db_session, admin)

    listing = await test_client.get("/api/v1/violations", headers=headers)
    assert listing.status_code == 200
    ids = {item["id"] for item in listing.json()["items"]}
    assert {two_sites["violation_a"].id, two_sites["violation_b"].id}.issubset(ids)

    for key in ("violation_a", "violation_b"):
        response = await test_client.get(f"/api/v1/violations/{two_sites[key].id}", headers=headers)
        assert response.status_code == 200


async def test_admin_can_assign_and_clear_a_site_scope(test_client, two_sites):
    created = await test_client.post(
        "/api/v1/auth/users",
        json={
            "username": "assigned-viewer",
            "role": "viewer",
            "site_id": two_sites["site_a"].id,
        },
    )
    assert created.status_code == 201
    assert created.json()["site_id"] == two_sites["site_a"].id

    user_id = created.json()["id"]
    # Rule 1: a viewer is a site-scoped role, so the site cannot be taken away from it - that
    # would leave an account whose role means nothing.
    cleared = await test_client.patch(f"/api/v1/auth/users/{user_id}", json={"site_id": None})
    assert cleared.status_code == 422
    moved = await test_client.patch(
        f"/api/v1/auth/users/{user_id}", json={"site_id": two_sites["site_b"].id}
    )
    assert moved.status_code == 200
    assert moved.json()["site_id"] == two_sites["site_b"].id

    unknown = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "bad-site", "role": "viewer", "site_id": 999},
    )
    assert unknown.status_code == 404


async def test_scoped_account_only_lists_and_reads_its_own_cameras(
    test_client, db_session, two_sites
):
    # A contractor administrator watches live, so it can list cameras; the contractor user
    # reads the record and no longer reaches the camera list at all.
    viewer = await _account(
        db_session, "camera-viewer", "contractor_admin", two_sites["site_a"].id, "خط التعبئة"
    )
    headers = await _bearer(db_session, viewer)

    listed = await test_client.get("/api/v1/cameras", headers=headers)
    assert listed.status_code == 200
    assert [camera["id"] for camera in listed.json()] == [two_sites["camera_a"].id]

    own = await test_client.get(f"/api/v1/cameras/{two_sites['camera_a'].id}", headers=headers)
    assert own.status_code == 200
    foreign = await test_client.get(f"/api/v1/cameras/{two_sites['camera_b'].id}", headers=headers)
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Camera not found"


async def test_scoped_supervisor_cannot_operate_another_site_camera(
    test_client, db_session, two_sites
):
    supervisor = await _account(
        db_session, "camera-supervisor", "site_supervisor", two_sites["site_a"].id
    )
    headers = await _bearer(db_session, supervisor)
    foreign_id = two_sites["camera_b"].id

    assert (
        await test_client.post(f"/api/v1/cameras/{foreign_id}/start", headers=headers)
    ).status_code == 404
    assert (
        await test_client.post(f"/api/v1/cameras/{foreign_id}/stop", headers=headers)
    ).status_code == 404
    assert (
        await test_client.put(
            f"/api/v1/cameras/{foreign_id}", json={"name": "hijacked"}, headers=headers
        )
    ).status_code == 404
    assert (
        await test_client.delete(f"/api/v1/cameras/{foreign_id}", headers=headers)
    ).status_code == 404


async def test_dashboard_counts_only_the_account_site(test_client, db_session, two_sites):
    viewer = await _account(
        db_session, "dash-viewer", "contractor_user", two_sites["site_a"].id, "خط التعبئة"
    )
    admin = await _account(db_session, "dash-admin", "platform_admin", None)

    scoped = await test_client.get(
        "/api/v1/dashboard?range=24h", headers=await _bearer(db_session, viewer)
    )
    global_view = await test_client.get(
        "/api/v1/dashboard?range=24h", headers=await _bearer(db_session, admin)
    )
    assert scoped.status_code == 200 and global_view.status_code == 200

    assert scoped.json()["total_cameras"] == 1
    assert global_view.json()["total_cameras"] == 2
    # The site count is part of the same scope: a confined account was told the installation
    # has two plants while every other number on the screen belonged to one.
    assert scoped.json()["sites"] == 1
    assert global_view.json()["sites"] == 2
    assert scoped.json()["total_events"] == 1
    assert global_view.json()["total_events"] == 2


async def test_stream_rejects_another_site_camera(test_client, db_session, two_sites):
    # A role that carries view_live: the site boundary is what this test is about, and a
    # contractor_user never reaches the camera lookup at all.
    viewer = await _account(db_session, "stream-viewer", "site_supervisor", two_sites["site_a"].id)
    headers = await _media_bearer(db_session, viewer)
    test_client.cookies.delete(media_cookie_name())

    foreign = await test_client.get(f"/api/v1/stream/{two_sites['camera_b'].id}", headers=headers)
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Camera not found"


async def test_a_zone_confined_account_reads_only_its_own_zone(test_client, db_session, two_sites):
    """The zone the permission table asks for is the zone the queries filter on.

    Two violations on one camera: one in the officer's zone, one in the next area. Before this
    the officer's zone was only checked for non-emptiness and the listing returned both.
    """
    other_zone = await _violation(db_session, two_sites["camera_a"], None, zone="خط التغليف")
    officer = await _account(
        db_session, "zone-officer", "hse_officer", two_sites["site_a"].id, "خط التعبئة"
    )
    headers = await _bearer(db_session, officer)

    listing = await test_client.get("/api/v1/violations", headers=headers)
    assert listing.status_code == 200
    ids = [item["id"] for item in listing.json()["items"]]
    assert ids == [two_sites["violation_a"].id]
    assert other_zone.id not in ids

    foreign = await test_client.get(f"/api/v1/violations/{other_zone.id}", headers=headers)
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Violation not found"

    # Resolving is the same read path with a write on the end of it.
    resolve = await test_client.post(
        f"/api/v1/violations/{other_zone.id}/resolve",
        json={"action": "تم إبلاغ المشرف"},
        headers=headers,
    )
    assert resolve.status_code == 404

    dashboard = await test_client.get("/api/v1/dashboard?range=24h", headers=headers)
    assert dashboard.status_code == 200
    assert dashboard.json()["total_events"] == 1
