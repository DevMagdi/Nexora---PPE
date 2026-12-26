"""A 2xx is delivery; what the body looked like is a diagnostic, not a retry.

The handler used to mark an alert delivered on any 2xx, and a first attempt to tighten that
refused an HTML body - which would have sent a working receiver (an enterprise intake page, a
proxy that accepted the POST, a ticketing connector with a receipt page) the same alert up to
ALERT_MAX_ATTEMPTS times and then recorded it as failed. The opposite of the bug.

So delivery stays status-only, and an HTML answer is written into the log with its shape, so a
broken integration is visible without duplicating alerts to a working one.
"""

from __future__ import annotations

import logging

import httpx
import pytest

from app.alerts import webhook_handler
from app.alerts.webhook_handler import WebhookHandler
from app.core.violation_checker import ViolationEvent


def make_violation() -> ViolationEvent:
    return ViolationEvent(camera_id=1, violation_type="NO-Hardhat", confidence=0.9, violation_id=1)


@pytest.fixture
def answering(monkeypatch):
    """Answer the POST with whatever body the test names, without touching the network."""
    answer = {"body": "", "status": 200, "content_type": "text/plain"}

    class Client(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            kwargs.pop("transport", None)
            super().__init__(*args, transport=httpx.MockTransport(_handler), **kwargs)

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            answer["status"],
            text=answer["body"],
            headers={"content-type": answer["content_type"]},
        )

    monkeypatch.setattr(webhook_handler.httpx, "AsyncClient", Client)
    monkeypatch.setattr(webhook_handler, "_shared_client", None)
    return answer


async def test_a_json_acknowledgement_is_delivered(answering):
    answering.update(body='{"ok": true}', content_type="application/json")

    assert await WebhookHandler("https://hooks.example.com/alert").send(make_violation()) is True
    await webhook_handler.aclose_shared_client()


async def test_an_html_receipt_page_is_delivered_once_and_recorded(answering, caplog):
    """The receiver took the alert; the page is a diagnostic, not a reason to send it again."""
    answering.update(
        body="\ufeff<!DOCTYPE html><html><body>Alert 42 received</body></html>",
        content_type="text/html",
    )

    with caplog.at_level(logging.WARNING, logger=webhook_handler.__name__):
        delivered = await WebhookHandler("https://hooks.example.com/alert").send(make_violation())

    assert delivered is True
    assert any(
        "HTML page" in record.getMessage() and "counted as delivered" in record.getMessage()
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]
    await webhook_handler.aclose_shared_client()


async def test_an_html_document_that_opens_with_a_comment_is_still_recognised(answering, caplog):
    answering.update(body="<!-- proxy --><html><body>ok</body></html>", content_type="text/html")

    with caplog.at_level(logging.WARNING, logger=webhook_handler.__name__):
        assert (
            await WebhookHandler("https://hooks.example.com/alert").send(make_violation()) is True
        )

    assert any("HTML page" in record.getMessage() for record in caplog.records)
    await webhook_handler.aclose_shared_client()


async def test_an_empty_200_is_delivered(answering):
    assert await WebhookHandler("https://hooks.example.com/alert").send(make_violation()) is True
    await webhook_handler.aclose_shared_client()


async def test_a_failure_status_is_not_delivered(answering):
    answering.update(status=500, body="boom")

    assert await WebhookHandler("https://hooks.example.com/alert").send(make_violation()) is False
    await webhook_handler.aclose_shared_client()
