"""Shutdown must not throw away alerts that are already owed.

Stopping the manager used to cancel the alert worker immediately, so every alert still sitting
in the queue was lost at exactly the moment an operator restarts the service. An alert is a row
now: shutdown gives the owed ones a bounded chance to go out, and anything left is still in the
database for the next start.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.alerts.base import AlertHandler
from app.alerts.dispatcher import AlertDispatcher
from app.alerts.outbox import SENT, AlertOutboxWorker, write_outbox_rows
from app.camera.manager import CameraManager
from app.core.config import settings
from app.db.models import AlertOutbox, Camera, Site, Violation, utc_now

RECORDED: list[dict] = []


class FakeDetector:
    def detect(self, frame):
        return []


class SlowChannel(AlertHandler):
    handler_type = "telegram"

    def __init__(self, delay: float = 0.1):
        self.delay = delay
        self.sent: list[int] = []

    async def send(self, violation) -> bool:
        await asyncio.sleep(self.delay)
        self.sent.append(violation.violation_id)
        return True


class StuckChannel(AlertHandler):
    handler_type = "telegram"

    def __init__(self):
        self.release = asyncio.Event()
        self.sent: list[int] = []

    async def send(self, violation) -> bool:
        await self.release.wait()
        self.sent.append(violation.violation_id)
        return True


async def _owed(db_session, count: int) -> list[int]:
    site = Site(name=f"مصنع-{uuid.uuid4().hex[:8]}", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    camera = Camera(
        name=f"كاميرا-{uuid.uuid4().hex[:6]}",
        site_id=site.id,
        source_type="rtsp",
        source_uri="rtsp://x/1",
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    ids: list[int] = []
    for _ in range(count):
        row = Violation(camera_id=camera.id, violation_type="NO-Hardhat", confidence=0.9)
        db_session.add(row)
        await db_session.commit()
        await db_session.refresh(row)
        await write_outbox_rows(db_session, row.id, ["telegram"], now=utc_now())
        ids.append(row.id)
    await db_session.commit()
    return ids


def _manager(db_session, channel: AlertHandler) -> CameraManager:
    manager = CameraManager(FakeDetector())
    dispatcher = AlertDispatcher([channel])
    manager._dispatcher = dispatcher
    manager._alert_outbox = AlertOutboxWorker(
        dispatcher, session_factory=async_sessionmaker(db_session.bind, expire_on_commit=False)
    )
    return manager


async def test_shutdown_sends_the_alerts_already_owed(db_session):
    await _owed(db_session, 3)
    channel = SlowChannel(delay=0.02)
    manager = _manager(db_session, channel)

    await manager.stop()

    assert len(channel.sent) == 3
    rows = (await db_session.execute(select(AlertOutbox))).scalars().all()
    assert {row.status for row in rows} == {SENT}


async def test_shutdown_is_bounded_and_keeps_what_it_could_not_send(db_session, monkeypatch):
    """A wedged mail server must not hold the process open, and must not lose the alert."""
    monkeypatch.setattr(settings, "ALERT_SHUTDOWN_DRAIN_SECONDS", 0.2)
    await _owed(db_session, 1)
    channel = StuckChannel()
    manager = _manager(db_session, channel)

    started = time.monotonic()
    await manager.stop()
    elapsed = time.monotonic() - started

    assert elapsed < 3.0  # bounded, not waiting forever on a wedged mail server
    assert manager._alert_task is None
    assert channel.sent == []
    row = (await db_session.execute(select(AlertOutbox))).scalars().one()
    await db_session.refresh(row)
    # Still owed: the row outlives the process, and the next start drains it.
    assert row.status in {"pending", "sending"}
    assert row.attempts >= 1


async def test_a_row_claimed_by_a_dead_worker_is_owed_again_after_its_lease(
    db_session, monkeypatch
):
    monkeypatch.setattr(settings, "ALERT_OUTBOX_CLAIM_LEASE_SECONDS", 1.0)
    await _owed(db_session, 1)
    row = (await db_session.execute(select(AlertOutbox))).scalars().one()
    # A process that died mid-send leaves the row claimed.
    row.status = "sending"
    row.claimed_at = utc_now() - timedelta(seconds=5)
    await db_session.commit()

    channel = SlowChannel(delay=0.0)
    worker = AlertOutboxWorker(
        AlertDispatcher([channel]),
        session_factory=async_sessionmaker(db_session.bind, expire_on_commit=False),
    )
    report = await worker.drain_once()

    assert report["sent"] == 1
    assert channel.sent == [row.violation_id]


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(settings, "ALERT_RETRY_BACKOFF_SECONDS", 0.0)
    RECORDED.clear()
