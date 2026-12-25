"""An acknowledged violation belongs to the person working it.

Three rules, one story. The sweep escalated a row a supervisor had acknowledged: it left their
queue, and when they tried to close the incident they were handling they got 403 - while the
record still showed their name as the owner. A record that names an owner who may not act is
worse than one that names nobody.

So: an acknowledged row does not escalate; the named owner can always close their own row; and
a row that was taken and is not being finished is surfaced as its own condition, because that
is a different failure and it is not solved by reassigning the row.
"""

from __future__ import annotations

from datetime import timedelta

from app.core.auth import hash_password
from app.db.models import Camera, Site, User, Violation, utc_now
from app.escalation_job import escalate_once
from tests.support import auth_headers


async def _site(db, name: str = "مصنع الاعتراف") -> Site:
    site = Site(name=name, kind="factory", location="المنطقة الصناعية")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _camera(db, site: Site) -> Camera:
    camera = Camera(
        name="CAM-ACK",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.60/live",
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
        zone=zone,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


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


async def test_an_acknowledged_row_does_not_escalate(db_session):
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    supervisor = await _account(db_session, "ack-sup", "site_supervisor", site.id)
    await _account(db_session, "ack-officer", "hse_officer", site.id, zone="A")
    row = await _row(db_session, camera, "site_supervisor", 200)
    row.acknowledged_at = utc_now()
    row.acknowledged_by = supervisor.id
    row.owner_user_id = supervisor.id
    await db_session.commit()

    moved = await escalate_once(db_session)

    assert row.id not in {item["violation_id"] for item in moved}
    await db_session.refresh(row)
    assert row.responsible_role == "site_supervisor"
    assert row.owner_user_id == supervisor.id


async def test_the_owner_can_close_the_row_they_acknowledged(test_client, db_session):
    """Even after it climbs past their role: the record names them, so they may finish it."""
    site = await _site(db_session, "مصنع الاعتراف 2")
    camera = await _camera(db_session, site)
    supervisor = await _account(db_session, "ack-sup2", "site_supervisor", site.id)
    row = await _row(db_session, camera, "site_supervisor", 200)
    headers = await auth_headers(db_session, supervisor)

    claimed = await test_client.post(f"/api/v1/violations/{row.id}/acknowledge", headers=headers)
    assert claimed.status_code == 200, claimed.text

    # The row climbs past them by hand - the sweep will not do it now, so this is the state a
    # restored dump or an operator can still produce.
    row.responsible_role = "hse_manager"
    await db_session.commit()

    closed = await test_client.post(
        f"/api/v1/violations/{row.id}/close",
        json={"action": "أوقف الخط وأعاد الخوذة"},
        headers=headers,
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"


async def test_a_taken_row_past_its_due_time_is_its_own_condition(test_client, db_session):
    site = await _site(db_session, "مصنع الاعتراف 3")
    camera = await _camera(db_session, site)
    manager = await _account(db_session, "ack-mgr", "hse_manager", site.id)
    taken = await _row(db_session, camera, "hse_manager", 300)
    taken.acknowledged_at = utc_now()
    taken.acknowledged_by = manager.id
    taken.owner_user_id = manager.id
    await db_session.commit()
    headers = await auth_headers(db_session, manager)

    queue = await test_client.get("/api/v1/violations/queue", headers=headers)
    assert queue.status_code == 200, queue.text
    body = queue.json()
    assert body["counts"]["acknowledged_overdue"] == 1, body["counts"]
    assert [row["id"] for row in body["acknowledged_overdue"]] == [taken.id]
    assert body["acknowledged_overdue"][0]["minutes_overdue"] >= 300

    dashboard = await test_client.get("/api/v1/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["acknowledged_overdue_events"] == 1, dashboard.json()
