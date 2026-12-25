"""What "waiting on me" means, now that it is not "everything at or below my level".

The queue used to count every open row at or below the viewer's level. For the site
administrator that is every open row at the site, so the most senior person in the plant was
told two violations were waiting on them while both sat with the officer who could act on
them. Being able to close a row is not the same as being the person it is waiting on.

A row is waiting on me when I can close it and it is assigned to my role, or when it is
assigned to nobody at all - that one is genuinely somebody's to pick up, and it shows for
everyone who could.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import text

from app.core.auth import hash_password
from app.db.models import Camera, Site, User, Violation, utc_now
from tests.support import auth_headers


async def _site(db) -> Site:
    site = Site(name="مصنع الانتظار", kind="factory", location="المنطقة الصناعية")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _camera(db, site: Site) -> Camera:
    camera = Camera(
        name="CAM-WAIT",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.40/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    return camera


async def _account(db, name: str, role: str, site_id: int, zone: str | None = None) -> User:
    user = User(
        username=name,
        role=role,
        site_id=site_id,
        # A zone-requiring role without a zone is refused at the door, by design.
        zone=zone,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _row(db, camera: Camera, role: str | None, kind: str = "NO-Hardhat") -> Violation:
    now = utc_now()
    row = Violation(
        camera_id=camera.id,
        violation_type=kind,
        confidence=0.9,
        timestamp=now - timedelta(minutes=30),
        responsible_role=role,
        due_at=now - timedelta(minutes=10),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def _waiting(client, db, user) -> int:
    response = await client.get("/api/v1/violations/queue", headers=await auth_headers(db, user))
    assert response.status_code == 200, response.text
    return response.json()["counts"]["waiting_on_me"]


async def test_the_count_names_the_person_it_is_waiting_on(test_client, db_session):
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    await _row(db_session, camera, "hse_officer")
    await _row(db_session, camera, "hse_officer", "NO-Vest")
    await _row(db_session, camera, "site_admin", "NO-Mask")

    officer = await _account(db_session, "wait-officer", "hse_officer", site.id, "خط التعبئة")
    supervisor = await _account(db_session, "wait-supervisor", "site_supervisor", site.id)
    admin = await _account(db_session, "wait-admin", "site_admin", site.id)

    # Two rows are the officer's; the administrator's one row is their own; the supervisor
    # owns nothing here and is not told otherwise.
    assert await _waiting(test_client, db_session, officer) == 2
    assert await _waiting(test_client, db_session, admin) == 1
    assert await _waiting(test_client, db_session, supervisor) == 0


async def test_a_row_nobody_owns_is_everybodys_to_pick_up(test_client, db_session):
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    unowned = await _row(db_session, camera, "hse_officer")
    # The column is NOT NULL with a default, so an unowned row is a legacy row rather than
    # something this code creates: written straight to the table, the way a restored dump
    # carries one.
    await db_session.execute(
        text("UPDATE violations SET responsible_role = '' WHERE id = :id"), {"id": unowned.id}
    )
    await db_session.commit()
    await _row(db_session, camera, "hse_officer", "NO-Vest")

    officer = await _account(db_session, "wait-officer2", "hse_officer", site.id, "خط التعبئة")
    admin = await _account(db_session, "wait-admin2", "site_admin", site.id)
    auditor = await _account(db_session, "wait-auditor", "auditor", site.id)

    assert await _waiting(test_client, db_session, officer) == 2
    assert await _waiting(test_client, db_session, admin) == 1
    # The auditor may read the queue and may not close anything, so nothing is theirs.
    assert await _waiting(test_client, db_session, auditor) == 0
