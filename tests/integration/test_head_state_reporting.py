from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime, timedelta

import pytest

from app.db.models import Camera, HeadStateTally, Site
from app.reports.shift import shift_window


def _bucket_inside_shift(shift_key: str, day: date) -> datetime:
    start, _ = shift_window(shift_key, day)
    return start.astimezone(UTC).replace(tzinfo=None) + timedelta(minutes=30)


async def test_dashboard_counts_uncertain_heads_separately_and_outside_the_rate(
    test_client, db_session, monkeypatch
):
    now = datetime(2026, 10, 24, 12, 30)
    monkeypatch.setattr("app.api.routes.dashboard.utc_now", lambda: now)
    site = Site(name="Factory", kind="factory")
    db_session.add(site)
    await db_session.flush()
    camera = Camera(
        name="Gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.flush()
    db_session.add_all(
        [
            HeadStateTally(
                camera_id=camera.id,
                bucket_start=now - timedelta(hours=1),
                helmet=6,
                no_helmet=2,
                uncertain=5,
            ),
            HeadStateTally(
                camera_id=camera.id,
                bucket_start=now - timedelta(hours=2),
                helmet=2,
                no_helmet=0,
                uncertain=0,
            ),
        ]
    )
    await db_session.commit()

    body = (await test_client.get("/api/v1/dashboard", params={"range": "24h"})).json()
    heads = body["head_states"]
    assert (heads["helmet"], heads["no_helmet"], heads["uncertain"]) == (8, 2, 5)
    assert heads["total"] == 15
    # The five unreadable heads are outside the denominator, not inside it and not ignored.
    assert heads["counted"] == 10
    assert heads["rate"] == pytest.approx(0.8)
    assert heads["samples"] == 2
    # The event figures are untouched: head states are not violations.
    assert body["total_events"] == 0


async def test_dashboard_reports_no_rate_when_nothing_could_be_judged(
    test_client, db_session, monkeypatch
):
    now = datetime(2026, 10, 24, 12, 30)
    monkeypatch.setattr("app.api.routes.dashboard.utc_now", lambda: now)
    site = Site(name="Factory", kind="factory")
    db_session.add(site)
    await db_session.flush()
    camera = Camera(
        name="Gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.flush()
    db_session.add(
        HeadStateTally(
            camera_id=camera.id,
            bucket_start=now - timedelta(hours=1),
            helmet=0,
            no_helmet=0,
            uncertain=5,
        )
    )
    await db_session.commit()

    heads = (await test_client.get("/api/v1/dashboard")).json()["head_states"]
    assert heads["uncertain"] == 5
    assert heads["counted"] == 0
    assert heads["rate"] is None


async def test_shift_report_gives_uncertain_heads_their_own_count_and_note(test_client, db_session):
    day = date(2026, 10, 24)
    site = Site(name="Factory", kind="factory")
    db_session.add(site)
    await db_session.flush()
    camera = Camera(
        name="Gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.flush()
    db_session.add(
        HeadStateTally(
            camera_id=camera.id,
            bucket_start=_bucket_inside_shift("morning", day),
            helmet=4,
            no_helmet=1,
            uncertain=3,
        )
    )
    await db_session.commit()

    response = await test_client.get(
        "/api/v1/reports/shift",
        params={"site_id": site.id, "day": day.isoformat(), "shift": "morning"},
    )
    assert response.status_code == 200
    body = response.json()
    heads = body["head_states"]
    assert (heads["helmet"], heads["no_helmet"], heads["uncertain"]) == (4, 1, 3)
    assert heads["counted"] == 5
    assert heads["rate"] == pytest.approx(0.8)
    assert any("غير محسومة" in note for note in body["notes"])
    assert "حالة الخوذة" in body["text"]
    # An uncertain head is not a violation and must not appear in the violation list.
    assert body["total"] == 0


async def test_head_state_export_cannot_present_uncertain_as_compliant(test_client, db_session):
    day = date(2026, 10, 24)
    site = Site(name="Factory", kind="factory")
    db_session.add(site)
    await db_session.flush()
    camera = Camera(
        name="Gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.flush()
    bucket = _bucket_inside_shift("morning", day)
    db_session.add_all(
        [
            HeadStateTally(
                camera_id=camera.id,
                bucket_start=bucket,
                helmet=0,
                no_helmet=0,
                uncertain=5,
            ),
            HeadStateTally(
                camera_id=camera.id,
                bucket_start=bucket + timedelta(hours=1),
                helmet=2,
                no_helmet=0,
                uncertain=3,
            ),
        ]
    )
    await db_session.commit()

    response = await test_client.get(
        "/api/v1/reports/head-states/export",
        params={"site_id": site.id, "day": day.isoformat(), "shift": "morning"},
    )
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 2

    unreadable, mixed = rows
    # An hour that produced only unreadable heads has no share at all, not a reassuring 100%.
    assert unreadable["uncertain"] == "5"
    assert unreadable["counted_heads"] == "0"
    assert unreadable["helmet_share_excluding_uncertain"] == ""
    assert "not compliance evidence" in unreadable["note"]
    # The three uncertain heads are outside the share of the hour that had verdicts too.
    assert mixed["counted_heads"] == "2"
    assert mixed["helmet_share_excluding_uncertain"] == "1.000"
    assert mixed["uncertain"] == "3"
    assert "not compliance evidence" in mixed["note"]


async def test_head_state_export_is_refused_for_a_site_the_account_cannot_read(
    test_client, db_session
):
    day = date(2026, 10, 24)
    site = Site(name="Factory", kind="factory")
    db_session.add(site)
    await db_session.commit()
    response = await test_client.get(
        "/api/v1/reports/head-states/export",
        params={"site_id": site.id + 500, "day": day.isoformat(), "shift": "morning"},
    )
    assert response.status_code == 404
