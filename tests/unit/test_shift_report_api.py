"""The shift report over HTTP: the door an inspector's report actually comes through."""

from __future__ import annotations

from datetime import UTC, date, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Camera, CameraHealthEvent, Site, User
from app.reports.shift import shift_window


async def _site(db_session: AsyncSession, name: str = "مصنع العاشر") -> Site:
    site = Site(name=name, kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    return site


async def _camera(db_session: AsyncSession, site: Site, name: str = "CAM-001") -> Camera:
    camera = Camera(
        name=name,
        source_type="file",
        source_uri="/downloads/real-input/site-only.mp4",
        enabled_classes=["NO-Hardhat"],
        zone_mode="silent",
        site_id=site.id,
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    return camera


async def test_the_report_covers_the_shift_and_names_the_camera_that_was_blind(
    test_client, db_session
) -> None:
    from app.db.models import Violation

    site = await _site(db_session)
    camera = await _camera(db_session, site)
    blind = await _camera(db_session, site, name="CAM-002")

    start, _ = shift_window("morning", date(2026, 12, 17))
    inside = start.astimezone(UTC).replace(tzinfo=None) + timedelta(minutes=30)
    db_session.add(
        Violation(
            camera_id=camera.id,
            violation_type="NO-Hardhat",
            zone="خط التعبئة",
            confidence=0.9,
            timestamp=inside,
            frame_path="camera_1/evidence.jpg",
        )
    )
    db_session.add(
        CameraHealthEvent(
            camera_id=blind.id,
            kind="stream_lost",
            severity="critical",
            message="لا يصل فيديو من الكاميرا منذ 3 دقائق.",
            created_at=inside,
        )
    )
    await db_session.commit()

    response = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-17&shift=morning"
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["total"] == 1
    assert body["shift_key"] == "morning"
    assert body["lines"][0]["camera"] == "CAM-001"
    assert body["lines"][0]["rule"] == "بدون خوذة سلامة"
    assert "#" in body["lines"][0]["evidence"]
    # The camera that caught nothing is in the report, and its outage is stated.
    coverage = {row["camera"]: row for row in body["coverage"]}
    assert set(coverage) == {"CAM-001", "CAM-002"}
    assert coverage["CAM-002"]["notes"]
    assert any("CAM-002" in note for note in body["notes"])
    assert "مصنع العاشر" in body["text"]


async def test_a_violation_outside_the_shift_is_not_in_the_report(test_client, db_session) -> None:
    from app.db.models import Violation

    site = await _site(db_session)
    camera = await _camera(db_session, site)
    start, _ = shift_window("morning", date(2026, 12, 17))
    # Ten minutes before the shift opened: the previous shift's business.
    before = start.astimezone(UTC).replace(tzinfo=None) - timedelta(minutes=10)
    db_session.add(
        Violation(
            camera_id=camera.id,
            violation_type="NO-Hardhat",
            zone="خط التعبئة",
            confidence=0.9,
            timestamp=before,
        )
    )
    await db_session.commit()

    response = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-17&shift=morning"
    )
    assert response.status_code == 200
    assert response.json()["total"] == 0


async def test_an_unknown_shift_is_refused_with_the_ones_that_exist(
    test_client, db_session
) -> None:
    site = await _site(db_session)
    response = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-17&shift=afternoon"
    )
    assert response.status_code == 422
    assert "morning" in response.text


async def test_an_account_confined_to_one_site_cannot_read_another(test_client, db_session) -> None:
    mine = await _site(db_session, "مصنعي")
    other = await _site(db_session, "مصنع آخر")
    confined = User(
        username="hse",
        password_hash="x",
        role="hse_officer",
        is_active=True,
        must_change_password=False,
        site_id=mine.id,
        # "hse" resolves to hse_officer, whose scope is a site and a zone. An account without
        # the zone its role requires is refused by the API before it reaches this route, so the
        # fixture carries one and the test measures the site boundary it is named after.
        zone="خط التعبئة",
    )
    db_session.add(confined)
    await db_session.commit()
    await db_session.refresh(confined)

    from tests.support import session_token

    token = await session_token(db_session, confined)
    headers = {"Authorization": f"Bearer {token}"}

    allowed = await test_client.get(
        f"/api/v1/reports/shift?site_id={mine.id}&day=2026-12-17&shift=morning", headers=headers
    )
    assert allowed.status_code == 200, allowed.text

    # Same answer as a site that does not exist, so the report cannot be used to discover it.
    denied = await test_client.get(
        f"/api/v1/reports/shift?site_id={other.id}&day=2026-12-17&shift=morning", headers=headers
    )
    assert denied.status_code == 404


async def test_the_shift_list_comes_from_the_server(test_client) -> None:
    response = await test_client.get("/api/v1/reports/shifts")
    assert response.status_code == 200
    keys = [row["key"] for row in response.json()]
    assert keys == ["morning", "evening", "night"]
    assert all(row["label"] for row in response.json())
    # Exactly one shift is the one the site is in, so the screen has a defensible default.
    assert sum(1 for row in response.json() if row["is_current"]) == 1
