"""The rows that are late with nobody above to take them.

The site administrator is the last role inside the plant: ``next_role_up`` returns None there,
so a violation that reaches them and is still late cannot be escalated any further. That set is
derived on read - past due, still open, at the top of the chain - because a "stuck" column would
be a second answer to a question the chain already answers, and the day it drifted nobody would
notice until the row went quiet.

The tests below are the four ways a row can look stranded and not be: it is not due yet, it is
already closed, it sits one step below the top where somebody can still take it, or its role is
one the catalogue does not know.
"""

from __future__ import annotations

from datetime import timedelta

from app.core.auth import hash_password
from app.db.models import Camera, Site, User, Violation, utc_now
from tests.support import auth_headers


async def _site(db, name: str = "مصنع الورق") -> Site:
    site = Site(name=name, kind="factory", location="المنطقة الصناعية")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _camera(db, site: Site) -> Camera:
    camera = Camera(
        name="CAM-STRANDED",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.30/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    return camera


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


async def _row(
    db,
    camera: Camera,
    *,
    role: str | None,
    due_minutes_ago: int | None,
    resolved: bool = False,
    violation_type: str = "NO-Hardhat",
) -> Violation:
    now = utc_now()
    row = Violation(
        camera_id=camera.id,
        violation_type=violation_type,
        confidence=0.9,
        timestamp=now - timedelta(minutes=30),
        responsible_role=role,
        due_at=None if due_minutes_ago is None else now - timedelta(minutes=due_minutes_ago),
        resolved_at=now if resolved else None,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def test_a_late_open_row_at_the_top_is_stranded_and_counted(test_client, db_session):
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    stranded = await _row(db_session, camera, role="site_admin", due_minutes_ago=90)
    await _row(db_session, camera, role="site_admin", due_minutes_ago=60, resolved=True)
    await _row(db_session, camera, role="site_admin", due_minutes_ago=-120)
    await _row(db_session, camera, role="hse_manager", due_minutes_ago=90, violation_type="NO-Vest")
    await _row(db_session, camera, role=None, due_minutes_ago=90, violation_type="NO-Mask")
    admin = await _account(db_session, "site-admin-stranded", "site_admin", site.id)
    headers = await auth_headers(db_session, admin)

    queue = await test_client.get("/api/v1/violations/queue", headers=headers)
    assert queue.status_code == 200, queue.text
    body = queue.json()
    assert body["counts"]["stranded"] == 1, body["counts"]
    assert [row["id"] for row in body["stranded"]] == [stranded.id]

    # The same number on the screen beside it, and the same number at either range: an item does
    # not stop being stranded because the dashboard is showing seven days instead of one.
    for range_key in ("24h", "7d"):
        dashboard = await test_client.get(
            f"/api/v1/dashboard?range={range_key}", headers=headers
        )
        assert dashboard.status_code == 200, dashboard.text
        assert dashboard.json()["stranded_events"] == 1, (range_key, dashboard.json())


async def test_a_row_one_step_below_the_top_is_not_stranded(test_client, db_session):
    """The manager can still be escalated past, so the row is not out of hands."""
    site = await _site(db_session, "مصنع الزجاج")
    camera = await _camera(db_session, site)
    await _row(db_session, camera, role="hse_manager", due_minutes_ago=200)
    admin = await _account(db_session, "site-admin-not-stranded", "site_admin", site.id)
    headers = await auth_headers(db_session, admin)

    body = (await test_client.get("/api/v1/violations/queue", headers=headers)).json()
    assert body["counts"]["stranded"] == 0, body["counts"]
    assert body["stranded"] == []
    dashboard = await test_client.get("/api/v1/dashboard", headers=headers)
    assert dashboard.json()["stranded_events"] == 0
