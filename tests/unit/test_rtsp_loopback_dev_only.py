"""RTSP loopback is a dev-only escape hatch, mirroring the HTTP one.

A local RTSP relay (mediamtx/FFmpeg on the same host) is useful for field trials and
for exercising the RTSP path without a physical camera. It must stay impossible in
staging and production, and the two loopback opt-ins must not unlock each other.
"""

from __future__ import annotations

import pytest

from app.camera.source_security import validate_http_uri, validate_rtsp_uri
from app.core.config import Settings, settings

LOCAL_RELAY = "rtsp://127.0.0.1:8554/live"


@pytest.fixture
def dev_relay_policy(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "dev")
    monkeypatch.setattr(settings, "ALLOW_LOOPBACK_RTSP_SOURCES", False)
    monkeypatch.setattr(settings, "ALLOW_LOOPBACK_HTTP_SOURCES", False)
    monkeypatch.setattr(
        settings,
        "ALLOWED_RTSP_PREFIXES",
        "rtsp://127.0.0.1:8554/live,rtsp://localhost:8554/live,rtsp://camera.test/live",
    )
    monkeypatch.setattr(settings, "ALLOWED_HTTP_CAMERA_PREFIXES", "http://camera.test/media")


def test_dev_rejects_loopback_rtsp_until_the_flag_is_set(dev_relay_policy):
    with pytest.raises(ValueError, match="Loopback"):
        validate_rtsp_uri(LOCAL_RELAY)


def test_dev_accepts_loopback_rtsp_when_the_flag_is_set(dev_relay_policy, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_LOOPBACK_RTSP_SOURCES", True)

    validate_rtsp_uri(LOCAL_RELAY)
    validate_rtsp_uri("rtsp://localhost:8554/live")


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_loopback_rtsp_flag_cannot_be_enabled_outside_dev(env):
    with pytest.raises(ValueError, match="development-only"):
        Settings(_env_file=None, APP_ENV=env, ALLOW_LOOPBACK_RTSP_SOURCES=True)


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_production_still_rejects_loopback_rtsp_even_if_the_flag_is_forced(
    dev_relay_policy, monkeypatch, env
):
    monkeypatch.setattr(settings, "APP_ENV", env)
    monkeypatch.setattr(settings, "ALLOW_LOOPBACK_RTSP_SOURCES", True)

    with pytest.raises(ValueError, match="Loopback"):
        validate_rtsp_uri(LOCAL_RELAY)
    with pytest.raises(ValueError, match="Localhost"):
        validate_rtsp_uri("rtsp://localhost:8554/live")


def test_rtsp_flag_does_not_unlock_loopback_http(dev_relay_policy, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_LOOPBACK_RTSP_SOURCES", True)

    with pytest.raises(ValueError, match="Loopback"):
        validate_http_uri("http://127.0.0.1/media/stream.mjpg")


def test_http_flag_does_not_unlock_loopback_rtsp(dev_relay_policy, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_LOOPBACK_HTTP_SOURCES", True)

    with pytest.raises(ValueError, match="Loopback"):
        validate_rtsp_uri(LOCAL_RELAY)


def test_loopback_rtsp_still_needs_an_allowlisted_prefix(dev_relay_policy, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_LOOPBACK_RTSP_SOURCES", True)
    monkeypatch.setattr(settings, "ALLOWED_RTSP_PREFIXES", "rtsp://camera.test/live")

    with pytest.raises(ValueError, match="ALLOWED_RTSP_PREFIXES"):
        validate_rtsp_uri(LOCAL_RELAY)


def test_loopback_rtsp_ipv6_forms_follow_the_same_rule(dev_relay_policy, monkeypatch):
    monkeypatch.setattr(settings, "ALLOWED_RTSP_PREFIXES", "rtsp://[::1]:8554/live")
    with pytest.raises(ValueError, match="Loopback"):
        validate_rtsp_uri("rtsp://[::1]:8554/live")

    monkeypatch.setattr(settings, "ALLOW_LOOPBACK_RTSP_SOURCES", True)
    validate_rtsp_uri("rtsp://[::1]:8554/live")
