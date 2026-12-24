"""A console start must carry what the camera was configured with.

Two things were dropped on this path and both are invisible until a client reads an alert:

- the work zone's name, so every event produced after a start from the screen had an empty
  zone while the same camera restarted by the service named the area correctly;
- the zone gate mode, so a camera set to `off` or `unanchored` came back as `anchored`.

The service-restart path already passed both, which is why nothing failed loudly: the two
start paths disagreed, and only one of them was ever exercised by the demo.
"""

from __future__ import annotations

import pytest

from app.api.routes import cameras as cameras_route
from app.core.config import settings


class RecordingManager:
    """Stands in for the camera manager and keeps the call the route made."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.zone_calls: list[tuple] = []
        self.last_error = None

    async def start_camera(
        self, camera_id, source_type, source_uri, enabled_classes=None, **kwargs
    ):
        self.calls.append(
            {
                "camera_id": camera_id,
                "source_type": source_type,
                "source_uri": source_uri,
                "enabled_classes": enabled_classes,
                **kwargs,
            }
        )
        return True

    def set_zones(self, camera_id, zones):
        # The route hands the worker the stored zones after a start; kept apart from the start
        # calls so a test can still count them.
        self.zone_calls.append((camera_id, zones))

    def get_last_error(self, camera_id):
        return None

    def camera_health(self, camera_id):
        return None

    def is_running(self, camera_id):
        return False

    def get_connection_status(self, camera_id):
        return "stopped"

    def set_zone_gate_mode(self, camera_id, mode):
        return True


@pytest.fixture
def rtsp_policy(monkeypatch):
    monkeypatch.setattr(settings, "ALLOWED_RTSP_PREFIXES", "rtsp://192.168.10.")


async def test_start_passes_the_zone_name_and_the_configured_gate(
    test_client, rtsp_policy, monkeypatch
):
    manager = RecordingManager()
    monkeypatch.setattr(cameras_route, "get_camera_manager", lambda request: manager)

    camera = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "CAM-01",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.20:554/stream1",
            "enabled_classes": ["helmet", "vest"],
        },
    )
    assert camera.status_code == 201, camera.text
    camera_id = camera.json()["id"]

    zone = await test_client.post(
        f"/api/v1/cameras/{camera_id}/zones",
        json={
            "name": "خط التعبئة",
            "kind": "work",
            "polygon": [[0.1, 0.2], [0.9, 0.2], [0.9, 0.95], [0.1, 0.95]],
            "is_enabled": True,
        },
    )
    assert zone.status_code == 201, zone.text

    gate = await test_client.patch(
        f"/api/v1/cameras/{camera_id}/zone-gate", json={"zone_gate_mode": "off"}
    )
    assert gate.status_code == 200, gate.text

    started = await test_client.post(f"/api/v1/cameras/{camera_id}/start")
    assert started.status_code == 200, started.text

    assert len(manager.calls) == 1
    call = manager.calls[0]
    zones = call["zones"]
    assert [z.name for z in zones] == ["خط التعبئة"]
    assert [z.kind for z in zones] == ["work"]
    assert call["zone_gate_mode"] == "off"
    assert call["zone_mode"] == "silent"
