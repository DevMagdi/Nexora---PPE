"""The failure panel must say when the zone, not the camera, is why nothing alerts.

An operator opens this panel because alerts are missing. If a camera there is quiet because
its zone covers nothing, the panel has to say so; otherwise the honest reading is "the camera
sees nothing", which is a different problem with a different fix.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Camera, Site, ZoneGateDrop


async def test_a_camera_with_dropped_alerts_is_named_on_the_failure_panel(
    test_client, db_session: AsyncSession
) -> None:
    site = Site(name="مصنع", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    camera = Camera(
        name="خط الخياطة",
        source_type="rtsp",
        source_uri="rtsp://x/y",
        enabled_classes=["helmet"],
        site_id=site.id,
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)

    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    db_session.add_all(
        [
            ZoneGateDrop(camera_id=camera.id, bucket=now - timedelta(minutes=10), dropped=5),
            ZoneGateDrop(camera_id=camera.id, bucket=now - timedelta(hours=3), dropped=7),
        ]
    )
    await db_session.commit()

    response = await test_client.get("/api/v1/alerts/failures")
    assert response.status_code == 200, response.text
    panel = response.json()["zone_gate"]
    assert panel == [{"camera": "خط الخياطة", "last_hour": 5, "last_day": 12}]
