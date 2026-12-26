"""Closing and acknowledging stamp the violation's site on their audit rows.

A site-scoped reader filters the trail on audit_logs.site_id; these two events carried NULL, so
the events a site HSE manager most needs were invisible to that manager while auth events on the
same site were stamped.
"""

from __future__ import annotations

from sqlalchemy import select

from app.core.auth import hash_password
from app.db.models import AuditLog, Camera, Site, User, Violation, utc_now
from tests.support import auth_headers


async def _fixture(db):
    site = Site(name="Stamp plant", kind="factory", location="Industrial zone")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    camera = Camera(
        name="Gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    violation = Violation(
        camera_id=camera.id, violation_type="NO-Hardhat", confidence=0.9, timestamp=utc_now()
    )
    db.add(violation)
    await db.commit()
    await db.refresh(violation)
    supervisor = User(
        username="stamp-supervisor",
        role="site_supervisor",
        site_id=site.id,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(supervisor)
    await db.commit()
    await db.refresh(supervisor)
    return site, violation, supervisor


async def _row(db, action: str, target_id: int) -> AuditLog:
    return (
        (
            await db.execute(
                select(AuditLog)
                .where(AuditLog.action == action, AuditLog.target_id == str(target_id))
                .order_by(AuditLog.id.desc())
            )
        )
        .scalars()
        .first()
    )


async def test_acknowledge_close_and_reopen_carry_the_site(test_client, db_session):
    site, violation, supervisor = await _fixture(db_session)
    headers = await auth_headers(db_session, supervisor)

    acknowledged = await test_client.post(
        f"/api/v1/violations/{violation.id}/acknowledge", headers=headers
    )
    assert acknowledged.status_code == 200, acknowledged.text
    assert (await _row(db_session, "violation.acknowledged", violation.id)).site_id == site.id

    closed = await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "Helmet handed out"},
        headers=headers,
    )
    assert closed.status_code == 200, closed.text
    assert (await _row(db_session, "violation.closed", violation.id)).site_id == site.id

    reopened = await test_client.post(
        f"/api/v1/violations/{violation.id}/reopen",
        json={"reason": "Seen again without a helmet"},
        headers=headers,
    )
    assert reopened.status_code == 200, reopened.text
    assert (await _row(db_session, "violation.reopened", violation.id)).site_id == site.id
