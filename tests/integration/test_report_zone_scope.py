"""A report is not a way around the zone rule.

An HSE officer confined to one zone holds ``view_reports``. Their queue showed the rows in their
zone; the shift report showed the whole plant, and so did the head-state export. That is the
queue's defect in the one place the rule never reached - the reports were written before the
rule existed, so there was nothing to consolidate.

The rule is applied here through the same function the list, the queue, the counts and the
evidence route call, and the cameras a zone account sees come from the zones actually drawn on
them rather than from the site.
"""

from __future__ import annotations

from datetime import UTC, timedelta

from app.core.auth import hash_password
from app.db.models import Camera, CameraZone, Site, User, Violation, utc_now
from app.reports.shift import current_shift, site_zone
from tests.support import auth_headers

ZONE_A = "خط التعبئة"
ZONE_B = "رصيف التحميل"


async def _fixture(db):
    site = Site(name="مصنع التقارير", kind="factory", location="المنطقة الصناعية")
    db.add(site)
    await db.commit()
    await db.refresh(site)

    inside = Camera(
        name="CAM-INSIDE",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.70/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    outside = Camera(
        name="CAM-OUTSIDE",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.71/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db.add_all([inside, outside])
    await db.commit()
    await db.refresh(inside)
    await db.refresh(outside)
    db.add_all(
        [
            CameraZone(camera_id=inside.id, name=ZONE_A, kind="work", polygon=[[0, 0]]),
            CameraZone(camera_id=outside.id, name=ZONE_B, kind="work", polygon=[[0, 0]]),
        ]
    )
    # The violation goes in the shift it is reported under, and the request is derived from the
    # same instant: this used to place it twenty minutes before "now" and always ask for the
    # morning shift, which is the same shift only while the site's clock is between 08:20 and
    # 16:20. Outside that band the report was correctly empty and the suite went red for the
    # time of day. `current_shift` names the shift from the same table the route builds its
    # window from, and the day is that instant's own day in the site's timezone, so the fixture
    # and the request cannot disagree about which shift it belongs to.
    now = utc_now()
    occurred = now - timedelta(minutes=20)
    day = occurred.replace(tzinfo=UTC).astimezone(site_zone()).date()
    shift = current_shift(occurred).key
    for camera, zone in ((inside, ZONE_A), (outside, ZONE_B)):
        db.add(
            Violation(
                camera_id=camera.id,
                violation_type="NO-Hardhat",
                zone=zone,
                confidence=0.9,
                timestamp=occurred,
                due_at=occurred + timedelta(minutes=100),
            )
        )
    officer = User(
        username="report-officer",
        role="hse_officer",
        site_id=site.id,
        zone=ZONE_A,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    manager = User(
        username="report-manager",
        role="hse_manager",
        site_id=site.id,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add_all([officer, manager])
    await db.commit()
    await db.refresh(officer)
    await db.refresh(manager)
    return site, officer, manager, day, shift


async def test_the_shift_report_carries_only_the_accounts_zone(test_client, db_session):
    site, officer, manager, day, shift = await _fixture(db_session)

    confined = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day={day}&shift={shift}",
        headers=await auth_headers(db_session, officer),
    )
    assert confined.status_code == 200, confined.text
    body = confined.json()
    assert body["total"] == 1, body
    assert [line["zone"] for line in body["lines"]] == [ZONE_A]

    # The manager is not zone-confined and sees both, so the difference is the account.
    whole = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day={day}&shift={shift}",
        headers=await auth_headers(db_session, manager),
    )
    assert whole.status_code == 200, whole.text
    assert whole.json()["total"] == 2, whole.json()


async def test_the_head_state_export_is_closed_to_the_zone_account_by_capability(
    test_client, db_session
):
    """The export is the second half of the same worry, and it is closed by a different lock.

    No role in the catalogue holds both ``export_data`` and a zone: the officer who could read
    the whole plant in the shift report cannot export at all. So the reachable defect was the
    report, and the export is scoped here as well - not because it was open, but because a
    capability can be granted later and the rule should already be in place when it is.
    """
    site, officer, manager, day, shift = await _fixture(db_session)
    url = f"/api/v1/reports/head-states/export?site_id={site.id}&day={day}&shift={shift}"

    refused = await test_client.get(url, headers=await auth_headers(db_session, officer))
    assert refused.status_code == 403, refused.text

    whole = await test_client.get(url, headers=await auth_headers(db_session, manager))
    assert whole.status_code == 200, whole.text
    # No head samples in this fixture, so the file is the header alone: the assertion is that
    # the manager gets a file at all, and the officer does not.
    assert whole.text.splitlines()[0].startswith("camera_id,camera,hour_utc")
