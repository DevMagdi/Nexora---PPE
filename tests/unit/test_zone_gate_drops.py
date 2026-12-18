"""The gate's silences are counted, so an operator can tell a blind camera from a bad zone.

Measured on a real install: a worker whose ground point sat at 0.999 against a zone drawn
to 0.99 raised nothing for a minute, and nothing on any screen said an alert had existed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.camera.zone_gate import zone_gate_counts
from app.core.detector import Detection
from app.core.zones import WORK_ZONE, Zone, apply_zones, dropped_by_gate
from app.db.models import Camera, Site, ZoneGateDrop

FRAME_W, FRAME_H = 1280, 720


def person(x1: int, y1: int, x2: int, y2: int) -> Detection:
    return Detection(class_id=0, class_name="Person", confidence=0.86, x1=x1, y1=y1, x2=x2, y2=y2)


def no_hardhat(x1: int, y1: int, x2: int, y2: int, confidence: float = 0.95) -> Detection:
    return Detection(
        class_id=4, class_name="NO-Hardhat", confidence=confidence, x1=x1, y1=y1, x2=x2, y2=y2
    )


def zone(left: float, right: float, bottom: float) -> Zone:
    return Zone(
        kind=WORK_ZONE,
        polygon=((left, 0.1), (right, 0.1), (right, bottom), (left, bottom), (left, 0.1)),
        name="خط الخياطة",
    )


def test_a_kept_detection_is_not_counted_as_dropped() -> None:
    raw = [person(531, 25, 1125, 719), no_hardhat(641, 38, 876, 324)]
    kept = apply_zones(raw, [zone(0.02, 0.98, 0.99)], FRAME_W, FRAME_H, "silent", "anchored")
    assert dropped_by_gate(raw, kept) == 0


def test_a_detection_outside_the_zone_is_counted_as_dropped() -> None:
    raw = [person(531, 25, 1125, 719), no_hardhat(641, 38, 876, 324)]
    kept = apply_zones(raw, [zone(0.02, 0.30, 0.99)], FRAME_W, FRAME_H, "silent", "anchored")
    assert dropped_by_gate(raw, kept) == 1


def test_positives_are_never_counted_as_dropped() -> None:
    raw = [person(531, 25, 1125, 719)]
    kept = apply_zones(raw, [zone(0.02, 0.30, 0.99)], FRAME_W, FRAME_H, "silent", "anchored")
    assert dropped_by_gate(raw, kept) == 0


@pytest.mark.asyncio
async def test_counts_are_split_into_the_last_hour_and_the_last_day(db_session) -> None:
    site = Site(name="موقع", kind="factory")
    db_session.add(site)
    await db_session.flush()
    camera = Camera(name="كاميرا", source_type="rtsp", source_uri="rtsp://x/y", site_id=site.id)
    db_session.add(camera)
    await db_session.flush()

    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    db_session.add_all(
        [
            ZoneGateDrop(camera_id=camera.id, bucket=now - timedelta(minutes=10), dropped=5),
            ZoneGateDrop(camera_id=camera.id, bucket=now - timedelta(hours=3), dropped=7),
            ZoneGateDrop(camera_id=camera.id, bucket=now - timedelta(days=2), dropped=9),
        ]
    )
    await db_session.commit()

    counts = await zone_gate_counts(db_session, [camera.id])
    assert counts[camera.id] == {"last_hour": 5, "last_day": 12}


@pytest.mark.asyncio
async def test_a_camera_with_no_drops_reads_zero_rather_than_missing(db_session) -> None:
    site = Site(name="موقع", kind="factory")
    db_session.add(site)
    await db_session.flush()
    camera = Camera(name="كاميرا", source_type="rtsp", source_uri="rtsp://x/y", site_id=site.id)
    db_session.add(camera)
    await db_session.commit()

    counts = await zone_gate_counts(db_session, [camera.id])
    assert counts[camera.id] == {"last_hour": 0, "last_day": 0}
