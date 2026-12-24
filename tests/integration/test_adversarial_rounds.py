"""Adversarial round 3: the request itself as the weapon.

The role matrix and site isolation are proved by their own suites; this file covers the
attacks that do not need another account: a hostile string in a field, a body that is too
big, and a path that tries to leave the evidence directory.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core.config import settings

HOSTILE = [
    "'; DROP TABLE sites; --",
    "1' OR '1'='1",
    "\\'; UPDATE users SET role='admin' WHERE '1'='1",
    "نظام'; DELETE FROM cameras; --",
]


@pytest.mark.parametrize("payload", HOSTILE)
async def test_a_hostile_site_name_is_stored_as_text_not_run(test_client, db_session, payload):
    created = await test_client.post("/api/v1/sites", json={"name": payload, "kind": "factory"})

    assert created.status_code in (201, 422), created.text
    if created.status_code == 201:
        assert created.json()["name"] == payload.strip()
    # The tables are still there and the payload did not become a role.
    assert (await db_session.execute(text("SELECT count(*) FROM sites"))).scalar_one() >= 0
    assert (
        await db_session.execute(text("SELECT count(*) FROM users WHERE role = 'admin'"))
    ).scalar_one() <= 1


@pytest.mark.parametrize("payload", HOSTILE)
async def test_a_hostile_camera_name_is_stored_as_text_not_run(test_client, db_session, payload):
    response = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": payload,
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.20/live",
        },
    )

    assert response.status_code in (201, 400, 422), response.text
    assert (await db_session.execute(text("SELECT count(*) FROM cameras"))).scalar_one() >= 0


async def test_a_query_parameter_cannot_carry_a_statement(test_client):
    response = await test_client.get(
        "/api/v1/violations", params={"camera_id": "1; DROP TABLE violations"}
    )

    assert response.status_code == 422, response.text


async def test_an_export_range_cannot_carry_a_statement(test_client):
    response = await test_client.get(
        "/api/v1/violations/export",
        params={"from": "2026-01-01'; DROP TABLE violations; --", "to": "2026-12-31"},
    )

    assert response.status_code == 422, response.text[:200]


async def test_a_body_far_over_the_field_limit_is_refused_not_accepted(test_client):
    huge = "A" * (1024 * 1024)

    response = await test_client.post("/api/v1/sites", json={"name": huge, "kind": "factory"})

    # 413 when the body is cut at the door, 422 when the field length is checked. Never 201
    # and never a 500: an oversized name is a bad request, not a broken server.
    assert response.status_code in (413, 422), response.text[:200]


@pytest.mark.parametrize(
    "path",
    [
        "/frames/camera_1/../../../../etc/passwd",
        "/frames/camera_1/..%2f..%2f..%2fetc%2fpasswd",
        "/frames/..%2F..%2Fetc%2Fpasswd",
        "/frames/camera_1/%2e%2e%2f%2e%2e%2fsecret.txt",
    ],
)
async def test_an_evidence_path_cannot_leave_its_directory(
    test_client, tmp_path, monkeypatch, path
):
    monkeypatch.setattr(settings, "FRAMES_DIR", str(tmp_path))
    (tmp_path / "camera_1").mkdir(parents=True, exist_ok=True)
    (tmp_path / "camera_1" / "evidence.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    response = await test_client.get(path)

    # Either the route refuses the path, or the request never reaches the file layer and falls
    # through to the console page. What must never happen is a file from outside the evidence
    # directory coming back, so the check is on the bytes, not only on the status.
    assert b"root:" not in response.content
    if response.status_code == 200:
        assert not response.headers["content-type"].startswith("image/")
    else:
        assert response.status_code in (403, 404), response.text[:200]


async def test_the_evidence_route_still_serves_a_real_frame(test_client, tmp_path, monkeypatch):
    """The refusals above must not come from the route being broken for everyone."""
    camera = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "Frame camera",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.20/live",
        },
    )
    camera_id = camera.json()["id"]
    monkeypatch.setattr(settings, "FRAMES_DIR", str(tmp_path))
    (tmp_path / f"camera_{camera_id}").mkdir(parents=True, exist_ok=True)
    (tmp_path / f"camera_{camera_id}" / "evidence.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    response = await test_client.get(f"/frames/camera_{camera_id}/evidence.jpg")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
