"""Zones through the API, because the editor comes later and the behaviour must be provable now.

These tests create a work zone over HTTP and check what the product stores and returns.
The frame-loop behaviour itself is covered in tests/unit/test_zones.py; this file proves
the API is a real door onto it and that a bad polygon cannot get in.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Camera

WORK_ZONE = {
    "name": "خط التعبئة",
    "kind": "work",
    "polygon": [[0.1, 0.2], [0.6, 0.2], [0.6, 0.9], [0.1, 0.9]],
}


async def _camera(db_session: AsyncSession, zone_mode: str = "silent") -> Camera:
    camera = Camera(
        name="Gate camera",
        source_type="file",
        source_uri="/downloads/real-input/site-only.mp4",
        enabled_classes=["NO-Hardhat"],
        zone_mode=zone_mode,
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    return camera


@pytest.mark.anyio
async def test_a_work_zone_can_be_created_and_listed(test_client, db_session) -> None:
    camera = await _camera(db_session)

    created = await test_client.post(f"/api/v1/cameras/{camera.id}/zones", json=WORK_ZONE)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["kind"] == "work"
    assert body["camera_id"] == camera.id
    # The polygon comes back closed, so a consumer never has to guess the last edge.
    assert body["polygon"][0] == body["polygon"][-1]

    listed = await test_client.get(f"/api/v1/cameras/{camera.id}/zones")
    assert listed.status_code == 200
    assert [zone["id"] for zone in listed.json()] == [body["id"]]


@pytest.mark.anyio
async def test_a_polygon_that_is_not_an_area_is_refused(test_client, db_session) -> None:
    camera = await _camera(db_session)

    too_few = await test_client.post(
        f"/api/v1/cameras/{camera.id}/zones",
        json={"name": "line", "kind": "work", "polygon": [[0.1, 0.1], [0.9, 0.9]]},
    )
    assert too_few.status_code == 422

    out_of_frame = await test_client.post(
        f"/api/v1/cameras/{camera.id}/zones",
        json={"name": "outside", "kind": "work", "polygon": [[0, 0], [1.4, 0], [1, 1]]},
    )
    assert out_of_frame.status_code == 422


@pytest.mark.anyio
async def test_an_unknown_zone_kind_is_refused(test_client, db_session) -> None:
    camera = await _camera(db_session)
    bad = await test_client.post(
        f"/api/v1/cameras/{camera.id}/zones",
        json={"name": "sometimes", "kind": "sometimes", "polygon": WORK_ZONE["polygon"]},
    )
    assert bad.status_code == 422


@pytest.mark.anyio
async def test_a_zone_can_be_deleted(test_client, db_session) -> None:
    camera = await _camera(db_session)
    created = await test_client.post(f"/api/v1/cameras/{camera.id}/zones", json=WORK_ZONE)
    zone_id = created.json()["id"]

    deleted = await test_client.delete(f"/api/v1/cameras/{camera.id}/zones/{zone_id}")
    assert deleted.status_code == 204

    listed = await test_client.get(f"/api/v1/cameras/{camera.id}/zones")
    assert listed.json() == []


@pytest.mark.anyio
async def test_zone_mode_is_switchable_and_validated(test_client, db_session) -> None:
    camera = await _camera(db_session, zone_mode="silent")

    ok = await test_client.patch(
        f"/api/v1/cameras/{camera.id}/zone-mode", json={"zone_mode": "whole_frame"}
    )
    assert ok.status_code == 200
    assert ok.json()["zone_mode"] == "whole_frame"

    rejected = await test_client.patch(
        f"/api/v1/cameras/{camera.id}/zone-mode", json={"zone_mode": "sometimes"}
    )
    assert rejected.status_code == 422
