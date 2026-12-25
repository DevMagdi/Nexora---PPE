"""The retention sweep: inert without an approval, and honest when it runs.

The product tells a client their record is kept for the number of days they set, and that
shortening it takes two people. These tests hold the sweep to both halves: an unapproved
setting must delete nothing at all, and an approved one must delete exactly what it covers -
the violation and its picture together, never one without the other.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from app.core.auth import hash_password
from app.db.models import (
    AuditLog,
    Camera,
    RetentionSetting,
    Site,
    User,
    Violation,
    utc_now,
)
from app.retention_job import sweep_once


async def _stage(db, tmp_path, *, approved: bool, days: int = 30):
    # A unique name per test: the fixture drops the schema, but a run that was interrupted
    # can leave a row behind and a duplicate site name would hide the real failure.
    site = Site(name=f"Retention plant {uuid4().hex[:8]}", kind="factory")
    db.add(site)
    await db.commit()
    await db.refresh(site)

    camera = Camera(
        name="Retention gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)

    approver = User(
        username="retention-approver",
        role="site_admin",
        site_id=site.id,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(approver)
    await db.commit()
    await db.refresh(approver)

    frame_dir = tmp_path / f"camera_{camera.id}"
    frame_dir.mkdir(parents=True, exist_ok=True)
    old_frame = frame_dir / "old.jpg"
    young_frame = frame_dir / "young.jpg"
    for path in (old_frame, young_frame):
        path.write_bytes(b"\xff\xd8\xff\xd9")

    old = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        confidence=0.9,
        timestamp=utc_now() - timedelta(days=days + 30),
        frame_path=f"camera_{camera.id}/old.jpg",
    )
    young = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        confidence=0.9,
        timestamp=utc_now() - timedelta(days=1),
        frame_path=f"camera_{camera.id}/young.jpg",
    )
    db.add_all([old, young])
    setting = RetentionSetting(
        site_id=site.id,
        evidence_days=days,
        violations_days=days,
        evidence_locked_days=days,
        updated_by=approver.id,
        approved_by=approver.id if approved else None,
        approval_id=7 if approved else None,
        approved_at=utc_now() if approved else None,
    )
    db.add(setting)
    await db.commit()
    await db.refresh(old)
    await db.refresh(young)
    return {
        "site": site,
        "camera": camera,
        "old": old,
        "young": young,
        "frames": (old_frame, young_frame),
        "approver_id": approver.id,
    }


async def test_an_unapproved_setting_deletes_nothing(db_session, tmp_path):
    staged = await _stage(db_session, tmp_path, approved=False)

    report = await sweep_once(session=db_session, frames_dir=tmp_path)

    assert report and report[0]["approved"] is False
    assert report[0]["deleted"] == 0
    assert await db_session.get(Violation, staged["old"].id) is not None
    assert staged["frames"][0].is_file()
    assert staged["frames"][1].is_file()


async def test_an_approved_setting_deletes_the_row_and_its_picture_together(db_session, tmp_path):
    staged = await _stage(db_session, tmp_path, approved=True, days=30)

    report = await sweep_once(session=db_session, frames_dir=tmp_path)

    assert report[0]["approved"] is True
    assert report[0]["deleted"] == 1
    assert report[0]["frames_removed"] == 1
    assert await db_session.get(Violation, staged["old"].id) is None
    assert await db_session.get(Violation, staged["young"].id) is not None
    assert not staged["frames"][0].exists()
    assert staged["frames"][1].is_file()

    audit = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "retention.deleted")))
        .scalars()
        .all()
    )
    assert len(audit) == 1
    details = audit[0].details
    assert details["count"] == 1
    assert details["approved_by"] == staged["approver_id"]
    assert details["approval_id"] == 7
    assert details["violations_days"] == 30
    assert details["cutoff"]


async def test_a_frame_path_outside_the_frames_directory_is_never_unlinked(db_session, tmp_path):
    staged = await _stage(db_session, tmp_path, approved=True, days=30)
    outside = tmp_path.parent / "outside-evidence.jpg"
    outside.write_bytes(b"\xff\xd8\xff\xd9")
    staged["old"].frame_path = str(outside)
    await db_session.commit()

    await sweep_once(session=db_session, frames_dir=tmp_path)

    # The row stays: it is the only pointer to a picture that may still exist, and a sweep
    # that cannot account for the evidence must not destroy the reference to it.
    assert await db_session.get(Violation, staged["old"].id) is not None
    assert outside.is_file()


async def test_sealed_evidence_is_held_past_the_retention_setting(db_session, tmp_path):
    """A record sealed for years is not deleted because somebody shortened the retention.

    `evidence_locked_days` used to be a stored number nothing read: a site could set evidence to
    be sealed for seven years and the sweep would still delete it after thirty days because the
    shorter setting said so.
    """
    staged = await _stage(db_session, tmp_path, approved=True, days=30)
    setting = (
        await db_session.execute(
            select(RetentionSetting).where(RetentionSetting.site_id == staged["site"].id)
        )
    ).scalar_one()
    # Kept for thirty days, sealed for a year: the seal is the longer promise.
    setting.evidence_locked_days = 365
    await db_session.commit()

    report = await sweep_once(session=db_session, frames_dir=tmp_path)

    assert report[0]["deleted"] == 0
    assert report[0]["held_by_lock"] == 1
    # The picture and the row are still together, and the row still points at a file that exists.
    assert await db_session.get(Violation, staged["old"].id) is not None
    assert staged["frames"][0].is_file()


async def test_after_the_seal_expires_the_sweep_deletes_row_and_picture_together(
    db_session, tmp_path
):
    staged = await _stage(db_session, tmp_path, approved=True, days=30)
    setting = (
        await db_session.execute(
            select(RetentionSetting).where(RetentionSetting.site_id == staged["site"].id)
        )
    ).scalar_one()
    setting.evidence_locked_days = 365
    await db_session.commit()

    # The same sweep, run once the seal has run out.
    report = await sweep_once(
        session=db_session,
        frames_dir=tmp_path,
        now=utc_now() + timedelta(days=400),
    )

    assert report[0]["deleted"] == 2  # the old one and the young one are both past the seal now
    assert report[0]["frames_removed"] == 2
    assert not staged["frames"][0].exists()
    assert not staged["frames"][1].exists()
    rows = (await db_session.execute(select(Violation))).scalars().all()
    assert rows == []
