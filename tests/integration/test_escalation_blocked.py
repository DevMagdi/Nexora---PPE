"""The sweep must not starve itself on rows it cannot move.

The batch is ordered by due time and capped at 200. A row with nobody above it to take it
returned None from the escalation and stayed in the batch - so two hundred of them meant no row
at that site ever escalated again, silently. The pilot we sell has supervisors and no officer:
this is reachable on day one.

So the rows are excluded from the batch, counted, logged, and shown to the site administrator.
"Nobody above this role exists" is a configuration error a person must see.
"""

from __future__ import annotations

from datetime import timedelta

from app.core.auth import hash_password
from app.db.models import Camera, Site, User, Violation, utc_now
from app.escalation_job import BATCH_SIZE, escalate_once
from tests.support import auth_headers


async def _site(db, name: str = "مصنع التوقف") -> Site:
    site = Site(name=name, kind="factory", location="المنطقة الصناعية")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _camera(db, site: Site) -> Camera:
    camera = Camera(
        name="CAM-BLOCKED",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.50/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    return camera


async def _row(db, camera: Camera, role: str, minutes_overdue: int) -> Violation:
    now = utc_now()
    row = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        confidence=0.9,
        timestamp=now - timedelta(minutes=minutes_overdue + 120),
        due_at=now - timedelta(minutes=minutes_overdue),
        responsible_role=role,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def test_a_row_with_nobody_above_it_does_not_hold_the_batch(db_session):
    """More stuck rows than one batch holds, and the movable row behind them still moves."""
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    # No supervisor, no officer, no manager: the administrator is the only role with a holder,
    # which is exactly the pilot shape.
    db_session.add(
        User(
            username="blocked-admin",
            role="site_admin",
            site_id=site.id,
            password_hash=hash_password("StrongPass!2026-Local"),
            is_active=True,
            must_change_password=False,
        )
    )
    await db_session.commit()

    stuck = []
    for index in range(BATCH_SIZE + 5):
        stuck.append(await _row(db_session, camera, "site_admin", 60 + index))
    # Older due time than everything above, so it sits at the head of the batch.
    movable = await _row(db_session, camera, "site_supervisor", 10_000)

    moved = await escalate_once(db_session)

    moved_ids = {item["violation_id"] for item in moved}
    assert movable.id in moved_ids, "the row that could move was starved by the ones that cannot"
    assert not (moved_ids & {row.id for row in stuck})
    await db_session.refresh(movable)
    assert movable.responsible_role == "site_admin"


async def test_the_stuck_rows_are_counted_and_listed_for_the_administrator(test_client, db_session):
    site = await _site(db_session, "مصنع التوقف 2")
    camera = await _camera(db_session, site)
    admin = User(
        username="blocked-admin-2",
        role="site_admin",
        site_id=site.id,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db_session.add(admin)
    await db_session.commit()
    await db_session.refresh(admin)

    stuck = await _row(db_session, camera, "site_admin", 90)
    await _row(db_session, camera, "site_supervisor", 90)  # movable, so not counted
    headers = await auth_headers(db_session, admin)

    queue = await test_client.get("/api/v1/violations/queue", headers=headers)
    assert queue.status_code == 200, queue.text
    body = queue.json()
    assert body["counts"]["blocked"] == 1, body["counts"]
    assert [row["id"] for row in body["blocked"]] == [stuck.id]

    dashboard = await test_client.get("/api/v1/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["blocked_events"] == 1, dashboard.json()
