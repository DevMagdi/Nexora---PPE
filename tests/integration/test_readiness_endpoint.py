"""Readiness must reflect the database and the camera workers, not just the process.

`/health` stays a liveness probe (a failing liveness check restarts the container).
`/ready` answers whether this process can actually serve: the database answers a query
and the camera manager exists. A camera that is down at a client site is reported as
degraded instead of pulling the whole service out of rotation.
"""

from __future__ import annotations

import pytest


async def test_ready_reports_database_and_workers(test_client):
    r = await test_client.get("/api/v1/ready")

    assert r.status_code == 200
    # The shape, not a frozen body: a probe needs the state, and the endpoint now names the
    # dependency it checked so a 503 can say which one is down. Asserting the exact dict made
    # this test fail the moment the answer got more useful, which is the wrong thing to pin.
    body = r.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"


async def test_ready_fails_when_the_database_does_not_answer(test_client, monkeypatch):
    from app.db import session as db_session

    class BrokenSession:
        async def __aenter__(self):
            raise RuntimeError("database is gone")

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(db_session, "AsyncSessionLocal", lambda: BrokenSession())

    r = await test_client.get("/api/v1/ready")

    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "unavailable"
    assert body["database"] == "down"
    # no connection strings, paths or driver detail leaks out of a probe
    assert "gone" not in r.text


async def test_ready_is_anonymous_so_a_probe_can_call_it(anon_client):
    r = await anon_client.get("/api/v1/ready")

    # A container probe has no login. It must never be told "unauthorized": the
    # answer is about state (200 ready, 503 not ready), not about credentials.
    assert r.status_code in (200, 503)
    assert "status" in r.json()


async def test_health_stays_a_plain_liveness_probe(test_client):
    r = await test_client.get("/api/v1/health")

    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


@pytest.mark.parametrize("field", ["workers", "cameras_running", "alert_queue_depth"])
def test_manager_snapshot_exposes_no_camera_identity(test_client, field):
    from app.camera.manager import CameraManager

    class _Detector:
        def detect(self, frame):
            return []

    manager = CameraManager(_Detector())
    snapshot = manager.health_snapshot()

    assert field in snapshot
    assert "degraded" in snapshot
    assert not any(isinstance(value, str) and "://" in value for value in snapshot.values())
