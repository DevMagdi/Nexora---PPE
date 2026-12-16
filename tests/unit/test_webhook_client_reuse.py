"""Webhook alerts share one pooled HTTP client, and shutdown closes it.

Every alert used to build a new `httpx.AsyncClient`, so each violation paid for a new TCP
and TLS handshake and threw the connection pool away afterwards. A site can produce
hundreds of alerts an hour.
"""

from __future__ import annotations

import httpx
import pytest

from app.alerts import webhook_handler
from app.alerts.webhook_handler import SlackWebhookHandler, WebhookHandler
from app.core.violation_checker import ViolationEvent


def make_violation(camera_id: int = 1) -> ViolationEvent:
    return ViolationEvent(
        camera_id=camera_id, violation_type="NO-Hardhat", confidence=0.9, violation_id=1
    )


@pytest.fixture
def fake_transport(monkeypatch):
    """Count requests and clients without touching the network."""
    created: list[httpx.AsyncClient] = []
    requests: list[str] = []

    class CountingClient(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            kwargs.pop("transport", None)
            super().__init__(*args, transport=httpx.MockTransport(_handler), **kwargs)
            created.append(self)

    def _handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(webhook_handler.httpx, "AsyncClient", CountingClient)
    monkeypatch.setattr(webhook_handler, "_shared_client", None)
    return created, requests


async def test_many_alerts_reuse_one_client(fake_transport):
    created, requests = fake_transport
    handler = WebhookHandler("https://hooks.example.com/alert")

    for _ in range(5):
        assert await handler.send(make_violation()) is True

    assert len(requests) == 5
    assert len(created) == 1, f"{len(created)} clients for 5 alerts"
    await webhook_handler.aclose_shared_client()


async def test_slack_and_generic_webhooks_share_the_same_client(fake_transport):
    created, _requests = fake_transport

    await WebhookHandler("https://hooks.example.com/alert").send(make_violation())
    await SlackWebhookHandler("https://hooks.slack.com/services/x").send(make_violation())

    assert len(created) == 1
    await webhook_handler.aclose_shared_client()


async def test_shutdown_closes_the_shared_client(fake_transport):
    created, _requests = fake_transport
    await WebhookHandler("https://hooks.example.com/alert").send(make_violation())
    client = created[0]
    assert not client.is_closed

    await webhook_handler.aclose_shared_client()

    assert client.is_closed
    assert webhook_handler._shared_client is None


async def test_a_failed_alert_keeps_the_client_usable(fake_transport):
    created, _requests = fake_transport
    handler = WebhookHandler("https://hooks.example.com/alert")

    await handler.send(make_violation())
    client = created[0]
    assert client.is_closed is False

    # a second alert reuses the same live client rather than rebuilding it
    await handler.send(make_violation())
    assert len(created) == 1
    assert client.is_closed is False
    await webhook_handler.aclose_shared_client()
