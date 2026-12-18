"""The failure panel must say when the repeat rules, not the camera, are why nothing alerted.

A cooldown and a rearm window exist so one incident is one alert. That is right and it is
silent: a supervisor looking at a quiet night cannot tell "nothing happened" from "we decided
not to tell you". These counts answer the second case, and they never enter the delivered
totals: a suppressed alert is not a delivered one.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AlertSuppression, Camera, Site


async def test_held_back_alerts_are_named_on_the_failure_panel(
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
            AlertSuppression(
                camera_id=camera.id,
                rule="helmet",
                reason="cooldown",
                bucket=now - timedelta(minutes=10),
                suppressed=2,
            ),
            AlertSuppression(
                camera_id=camera.id,
                rule="helmet",
                reason="rearm",
                bucket=now - timedelta(hours=3),
                suppressed=3,
            ),
        ]
    )
    await db_session.commit()

    response = await test_client.get("/api/v1/alerts/failures")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["suppressed"] == [{"camera": "خط الخياطة", "last_hour": 2, "last_day": 5}]
    assert body["suppressed_by_reason"] == {"cooldown": 2, "rearm": 3}
    # A suppressed alert is not a delivery failure and must not be counted as one.
    assert body["last_7_days"] == 0
    assert body["recent"] == []


async def test_a_camera_with_nothing_held_back_is_not_listed(
    test_client, db_session: AsyncSession
) -> None:
    site = Site(name="مصنع", kind="factory")
    db_session.add(site)
    await db_session.commit()
    camera = Camera(
        name="كاميرا هادئة",
        source_type="rtsp",
        source_uri="rtsp://x/z",
        enabled_classes=["helmet"],
        site_id=site.id,
    )
    db_session.add(camera)
    await db_session.commit()

    response = await test_client.get("/api/v1/alerts/failures")
    assert response.status_code == 200, response.text
    assert response.json()["suppressed"] == []
