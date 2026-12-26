"""The webhook body is a contract a client's IT builds against.

A supervisor's system receives the POST and has to say where to walk. Camera numbers alone
send someone to the wrong end of the plant, so the body carries the zone, and it carries the
time the evidence was captured rather than the time the POST left.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.alerts import webhook_handler as module
from app.alerts.base import ViolationEvent


@pytest.mark.asyncio
async def test_the_body_names_the_zone_and_the_capture_time(monkeypatch) -> None:
    captured: dict = {}

    class _Resp:
        # The real httpx.Response carries both; the handler now reads the body to tell an
        # acknowledgement from an HTML error page that returned 200.
        status_code = 200
        text = ""

        def raise_for_status(self) -> None: ...

    class _Client:
        is_closed = False

        async def post(self, url, json=None, timeout=None):
            captured["url"] = url
            captured["json"] = json
            return _Resp()

        async def aclose(self) -> None: ...

    monkeypatch.setattr(module, "shared_client", lambda: _Client())
    occurred = datetime(2026, 12, 18, 17, 1, 15, tzinfo=UTC)
    event = ViolationEvent(
        camera_id=2,
        violation_type="NO-Gloves",
        confidence=0.6877,
        frame_path="camera_2/violation_1.jpg",
        violation_id=3,
        zone="خط التعبئة",
        occurred_at=occurred,
    )
    handler = module.WebhookHandler("http://127.0.0.1:9099/alerts")
    assert await handler.send(event) is True

    body = captured["json"]
    assert body["zone"] == "خط التعبئة"
    assert body["violation_id"] == 3
    assert body["frame_path"] == "camera_2/violation_1.jpg"
    assert body["timestamp"] == occurred.isoformat()
    assert body["confidence"] == 0.6877
