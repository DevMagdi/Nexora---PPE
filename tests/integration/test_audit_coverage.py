"""What the audit trail records beyond a change: reads, refusals, and who may read the log.

An incident asks three questions the old trail could not answer: who looked at the evidence,
who tried to do something they were not allowed to, and who read the record itself. The HSE
officer owns the safety record, so the log is not the administrator's private file.
"""

from __future__ import annotations

from sqlalchemy import select

from app.db.models import AuditLog, Camera, Site, Violation, utc_now
from tests.support import auth_headers


async def _account(db, name: str, role: str, site_id: int | None = None):
    from app.core.auth import hash_password
    from app.db.models import User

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


async def _site_and_violation(db):
    site = Site(name="Audit Site", kind="factory")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    camera = Camera(
        name="Gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.30:554/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    violation = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        confidence=0.9,
        timestamp=utc_now(),
    )
    db.add(violation)
    await db.commit()
    await db.refresh(violation)
    return site, violation


async def _actions(db) -> list[str]:
    return list((await db.execute(select(AuditLog.action))).scalars().all())


async def test_an_export_is_recorded_with_its_shape(test_client, db_session):
    site, _ = await _site_and_violation(db_session)
    hse = await _account(db_session, "audit-hse", "hse_manager", site.id)

    response = await test_client.get(
        f"/api/v1/violations/export?site_id={site.id}", headers=await auth_headers(db_session, hse)
    )
    assert response.status_code == 200
    assert "violations.exported" in await _actions(db_session)


async def test_a_shift_report_is_recorded(test_client, db_session):
    site, _ = await _site_and_violation(db_session)
    hse = await _account(db_session, "audit-hse-2", "hse_manager", site.id)

    response = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-24&shift=morning",
        headers=await auth_headers(db_session, hse),
    )
    assert response.status_code == 200
    assert "report.shift_generated" in await _actions(db_session)


async def test_a_refusal_is_recorded_with_the_capability(test_client, db_session):
    from app.core.auth import reset_denial_throttle

    reset_denial_throttle()
    site, _ = await _site_and_violation(db_session)
    viewer = await _account(db_session, "audit-viewer", "viewer", site.id)

    response = await test_client.get(
        "/api/v1/metrics", headers=await auth_headers(db_session, viewer)
    )
    assert response.status_code == 403

    rows = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "auth.denied")))
        .scalars()
        .all()
    )
    assert rows
    assert rows[-1].target_type == "permission"
    assert rows[-1].target_id
    assert rows[-1].details["path"] == "/api/v1/metrics"


async def test_an_hse_manager_can_read_the_audit_trail_and_the_read_is_recorded(
    test_client, db_session
):
    """The trail is open to the roles the table gives view_audit: the safety manager, a site
    administrator, the platform operator and the auditor. The officer works alerts, not the
    trail."""
    site, _ = await _site_and_violation(db_session)
    hse = await _account(db_session, "audit-hse-3", "hse_manager", site.id)

    response = await test_client.get(
        "/api/v1/auth/audit-log", headers=await auth_headers(db_session, hse)
    )
    assert response.status_code == 200, response.text
    assert "audit.read" in await _actions(db_session)


async def test_a_viewer_still_cannot_read_the_audit_trail(test_client, db_session):
    site, _ = await _site_and_violation(db_session)
    viewer = await _account(db_session, "audit-viewer-2", "viewer", site.id)

    response = await test_client.get(
        "/api/v1/auth/audit-log", headers=await auth_headers(db_session, viewer)
    )
    assert response.status_code == 403
