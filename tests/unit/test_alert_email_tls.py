"""The email handler must speak TLS the way the relay in front of it expects.

start_tls was hardcoded, so a plain internal relay could never receive an alert. The mode
is now a setting with three explicit values, and each one has to reach aiosmtplib as the
transport it names.
"""

from __future__ import annotations

import logging

import pytest

from app.alerts import email_handler as module
from app.alerts.email_handler import EmailHandler
from app.core.config import settings
from app.core.violation_checker import ViolationEvent


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(settings, "SENDER_EMAIL", "plant@example.test")
    monkeypatch.setattr(settings, "RECEIVER_EMAIL", "supervisor@example.test")
    monkeypatch.setattr(settings, "EMAIL_PASSWORD", "not-a-real-password")
    monkeypatch.setattr(settings, "SMTP_HOST", "relay.plant.local")
    monkeypatch.setattr(settings, "SMTP_PORT", 25)


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    async def fake_send(message, **kwargs):
        calls.append(kwargs)
        return {}, ""

    monkeypatch.setattr(module.aiosmtplib, "send", fake_send)
    return calls


def violation() -> ViolationEvent:
    return ViolationEvent(camera_id=3, violation_type="NO-Hardhat", confidence=0.91)


async def test_starttls_is_the_default_and_upgrades_the_connection(configured, captured):
    assert settings.SMTP_TLS_MODE == "starttls"
    assert await EmailHandler().send(violation()) is True
    assert captured[0]["start_tls"] is True
    assert captured[0].get("use_tls") is not True


async def test_implicit_tls_is_a_mode_of_its_own(configured, captured, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_TLS_MODE", "ssl")
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    assert await EmailHandler().send(violation()) is True
    # aiosmtplib refuses start_tls together with use_tls, so only one may be set
    assert captured[0]["use_tls"] is True
    assert captured[0].get("start_tls") is not True


async def test_a_plain_relay_works_and_says_out_loud_that_it_is_plain(
    configured, captured, monkeypatch, caplog
):
    monkeypatch.setattr(settings, "SMTP_TLS_MODE", "plain")
    with caplog.at_level(logging.WARNING):
        assert await EmailHandler().send(violation()) is True
    assert captured[0]["start_tls"] is False
    assert captured[0]["use_tls"] is False
    assert any("clear text" in record.message for record in caplog.records)


async def test_an_unknown_mode_is_rejected_at_startup(monkeypatch):
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(SMTP_TLS_MODE="opportunistic")
