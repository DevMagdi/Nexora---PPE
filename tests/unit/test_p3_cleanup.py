"""The remaining P3 items: marker, metrics format, stale threshold, container limits."""

from __future__ import annotations

import time

import pytest
import yaml

from app.camera.manager import CameraManager, _CameraEntry
from app.core.config import settings


def test_the_unused_slow_marker_is_gone():
    pyproject = (__import__("pathlib").Path("pyproject.toml")).read_text()

    assert "slow:" not in pyproject
    assert "markers" not in pyproject or "slow" not in pyproject.split("markers")[1][:300]


async def test_prometheus_metrics_are_exported(test_client):
    body = await test_client.get("/api/v1/metrics/prometheus")

    assert body.status_code == 200
    assert body.headers["content-type"].startswith("text/plain")
    assert "# TYPE mantik_cameras_running gauge" in body.text
    assert "mantik_alert_queue_depth 0" in body.text


async def test_prometheus_metrics_require_an_admin(anon_client):
    r = await anon_client.get("/api/v1/metrics/prometheus")

    assert r.status_code == 401


async def test_the_json_metrics_endpoint_keeps_its_shape(test_client):
    r = await test_client.get("/api/v1/metrics")

    assert r.status_code == 200
    # `inference` was added beside the original two: the shared model's completed and
    # dropped counts belong where an operator looks for load, and the old keys stay.
    assert set(r.json()) == {"cameras_active", "cameras", "inference"}
    assert isinstance(r.json()["inference"], dict | list)


def _entry(interval: float, age: float) -> _CameraEntry:
    entry = _CameraEntry(camera_id=1, source=None)  # type: ignore[arg-type]
    entry.frame_seq = 5
    entry.frame_interval_seconds = interval
    entry.last_frame_at = time.monotonic() - age
    return entry


def test_a_slow_camera_is_not_called_dead(monkeypatch):
    monkeypatch.setattr(settings, "CAMERA_FRAME_STALE_SECONDS", 15.0)
    monkeypatch.setattr(settings, "CAMERA_FRAME_STALE_CAP_SECONDS", 120.0)
    manager = CameraManager(detector=_Detector())

    # 20s between frames: the fixed 15s threshold used to call this camera stopped
    slow = _entry(interval=20.0, age=16.0)
    assert manager._stale_after(slow) == pytest.approx(60.0)

    # a camera that genuinely stopped is still noticed, and the cap bounds the wait
    very_slow = _entry(interval=100.0, age=90.0)
    assert manager._stale_after(very_slow) == pytest.approx(120.0)
    assert 90.0 < manager._stale_after(very_slow) <= 120.0


def test_a_normal_camera_keeps_the_configured_threshold(monkeypatch):
    monkeypatch.setattr(settings, "CAMERA_FRAME_STALE_SECONDS", 15.0)
    manager = CameraManager(detector=_Detector())

    fast = _entry(interval=0.2, age=1.0)
    assert manager._stale_after(fast) == pytest.approx(15.0)


def test_a_camera_that_never_delivered_a_frame_uses_the_floor(monkeypatch):
    monkeypatch.setattr(settings, "CAMERA_FRAME_STALE_SECONDS", 15.0)
    manager = CameraManager(detector=_Detector())

    assert manager._stale_after(_entry(interval=0.0, age=1.0)) == pytest.approx(15.0)


def test_the_app_container_has_cpu_and_memory_limits():
    compose = yaml.safe_load((__import__("pathlib").Path("docker-compose.yml")).read_text())
    limits = compose["services"]["app"]["deploy"]["resources"]["limits"]

    assert "cpus" in limits and "memory" in limits
    reservations = compose["services"]["app"]["deploy"]["resources"]["reservations"]
    assert "cpus" in reservations and "memory" in reservations


class _Detector:
    def detect(self, frame):
        return []
