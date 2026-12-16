"""One CSV export may not pull an unbounded number of rows into memory.

The endpoint builds the whole document in a single string, so an export over a long
date range could exhaust the process. Above the configured cap the request is refused
with an error that names the limit and tells the caller to narrow the range.
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.db.models import Camera, Violation


async def _seed(db_session, count: int) -> Camera:
    cam = Camera(
        name="Export Cam",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        enabled_classes=["helmet", "vest"],
    )
    db_session.add(cam)
    await db_session.commit()
    await db_session.refresh(cam)
    for _ in range(count):
        db_session.add(Violation(camera_id=cam.id, violation_type="NO-Hardhat", confidence=0.9))
    await db_session.commit()
    return cam


async def test_export_refuses_more_rows_than_the_limit(test_client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "EXPORT_MAX_ROWS", 2)
    await _seed(db_session, 3)

    r = await test_client.get("/api/v1/violations/export")

    assert r.status_code == 400
    detail = r.json()["detail"]
    assert "2" in detail
    assert "3" in detail
    assert "Narrow the date range" in detail


async def test_export_at_the_limit_still_succeeds(test_client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "EXPORT_MAX_ROWS", 2)
    await _seed(db_session, 2)

    r = await test_client.get("/api/v1/violations/export")

    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert r.text.count("NO-Hardhat") == 2


async def test_narrowing_the_range_brings_the_export_back_under_the_limit(
    test_client, db_session, monkeypatch
):
    monkeypatch.setattr(settings, "EXPORT_MAX_ROWS", 1)
    await _seed(db_session, 2)

    r = await test_client.get(
        "/api/v1/violations/export",
        params={"from": "2999-01-01T00:00:00", "to": "2999-01-02T00:00:00"},
    )

    assert r.status_code == 200
    assert r.text.count("NO-Hardhat") == 0


@pytest.mark.parametrize("value", [0, -1])
def test_export_limit_must_be_positive(value):
    with pytest.raises(ValueError):
        settings.__class__(_env_file=None, EXPORT_MAX_ROWS=value)
