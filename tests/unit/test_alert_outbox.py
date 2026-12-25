"""An alert is owed until it is delivered.

These tests are about the promise: the alert is a row written with its violation, a slow channel
costs time rather than the alert, a failure is retried on a doubling wait, and after the
attempts the installation allows the row is marked failed for good instead of being tried
forever. A row is unique per violation and channel, so a retry cannot ring a supervisor twice.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.alerts.base import AlertHandler
from app.alerts.dispatcher import AlertDispatcher
from app.alerts.outbox import (
    FAILED,
    PENDING,
    SENT,
    AlertOutboxWorker,
    retry_delay,
    write_outbox_rows,
)
from app.core.config import settings
from app.core.violation_checker import ViolationEvent
from app.db.models import AlertOutbox, Camera, Site, Violation, utc_now


def make_violation(violation_id: int | None = 7) -> ViolationEvent:
    return ViolationEvent(
        camera_id=1,
        violation_type="NO-Hardhat",
        confidence=0.9,
        violation_id=violation_id,
    )


class Recorder(AlertHandler):
    """A channel that answers however the test tells it to."""

    handler_type = "telegram"

    def __init__(self, channel: str = "telegram", *, fail_times: int = 0) -> None:
        self.handler_type = channel
        self.calls = 0
        self.fail_times = fail_times
        self.last_error = "the phone was offline"

    async def send(self, violation) -> bool:
        self.calls += 1
        return self.calls > self.fail_times


class Stalled(AlertHandler):
    """A mail server that accepts the connection and never answers."""

    handler_type = "email"

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.sent = 0

    async def send(self, violation) -> bool:
        self.started.set()
        await self.release.wait()
        self.sent += 1
        return True


async def _violation(db_session, *, camera_id: int = 1) -> Violation:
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
    row = Violation(camera_id=camera.id, violation_type="NO-Hardhat", confidence=0.9)
    db_session.add(row)
    await db_session.commit()
    await db_session.refresh(row)
    return row


def _factory(db_session):
    return async_sessionmaker(db_session.bind, expire_on_commit=False)


async def test_the_alert_is_a_row_written_with_its_violation(db_session):
    """The row exists before anything is sent, so a crash cannot lose it."""
    violation = await _violation(db_session)
    written = await write_outbox_rows(db_session, violation.id, ["telegram", "email"])
    await db_session.commit()

    assert written == 2
    rows = (
        (await db_session.execute(select(AlertOutbox).order_by(AlertOutbox.channel)))
        .scalars()
        .all()
    )
    assert [row.channel for row in rows] == ["email", "telegram"]
    assert {row.status for row in rows} == {PENDING}
    assert {row.attempts for row in rows} == {0}


async def test_a_duplicate_enqueue_is_the_same_alert_not_a_second_one(db_session):
    violation = await _violation(db_session)
    await write_outbox_rows(db_session, violation.id, ["telegram"])
    written = await write_outbox_rows(db_session, violation.id, ["telegram"])
    await db_session.commit()

    assert written == 0
    assert len((await db_session.execute(select(AlertOutbox))).scalars().all()) == 1


async def test_a_sent_alert_is_never_sent_again(db_session):
    violation = await _violation(db_session)
    await write_outbox_rows(db_session, violation.id, ["telegram"])
    await db_session.commit()

    channel = Recorder()
    worker = AlertOutboxWorker(AlertDispatcher([channel]), session_factory=_factory(db_session))
    first = await worker.drain_once()
    second = await worker.drain_once()

    assert first["sent"] == 1
    assert second["claimed"] == 0
    assert channel.calls == 1
    row = (await db_session.execute(select(AlertOutbox))).scalars().one()
    await db_session.refresh(row)
    assert row.status == SENT
    assert row.sent_at is not None


@pytest.fixture(autouse=True)
def captured(monkeypatch):
    """Keep the outcome rows in memory: the dispatcher writes alert_log through its own session,
    and this test's database belongs to the test's event loop."""
    calls: list[dict] = []

    async def fake(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr("app.alerts.dispatcher.record_alert_log", fake)
    return calls


async def test_a_failure_is_owed_again_after_the_wait(db_session, monkeypatch, captured):
    """A phone that was offline for a minute is not a broken channel."""
    monkeypatch.setattr(settings, "ALERT_RETRY_BACKOFF_SECONDS", 5.0)
    violation = await _violation(db_session)
    await write_outbox_rows(db_session, violation.id, ["telegram"])
    await db_session.commit()

    channel = Recorder(fail_times=1)
    worker = AlertOutboxWorker(AlertDispatcher([channel]), session_factory=_factory(db_session))
    moment = utc_now()
    first = await worker.drain_once(now=moment)

    assert first["retried"] == 1
    row = (await db_session.execute(select(AlertOutbox))).scalars().one()
    await db_session.refresh(row)
    assert row.status == PENDING
    assert row.attempts == 1
    assert row.next_attempt_at > moment
    # One outcome row per attempt, with the handler's reason classified, so the failure screen
    # says what happened rather than showing nothing.
    assert len(captured) == 1
    assert captured[0]["success"] is False
    assert captured[0]["error_msg"]

    # Not due yet: the next pass leaves it alone.
    too_soon = await worker.drain_once(now=moment)
    assert too_soon["claimed"] == 0

    later = await worker.drain_once(now=moment + timedelta(seconds=6))
    assert later["sent"] == 1
    await db_session.refresh(row)
    assert row.status == SENT


async def test_after_the_last_attempt_it_is_failed_for_good(db_session):
    violation = await _violation(db_session)
    await write_outbox_rows(db_session, violation.id, ["telegram"], max_attempts=2)
    await db_session.commit()

    channel = Recorder(fail_times=99)
    worker = AlertOutboxWorker(AlertDispatcher([channel]), session_factory=_factory(db_session))
    moment = utc_now()
    await worker.drain_once(now=moment)
    second = await worker.drain_once(now=moment + timedelta(seconds=3600))

    assert second["failed"] == 1
    row = (await db_session.execute(select(AlertOutbox))).scalars().one()
    await db_session.refresh(row)
    assert row.status == FAILED
    assert row.attempts == 2
    assert row.last_error

    # Failed for good: a later pass does not try a third time.
    third = await worker.drain_once(now=moment + timedelta(days=1))
    assert third["claimed"] == 0
    assert channel.calls == 2


async def test_a_channel_that_is_no_longer_configured_is_reported_not_dropped(db_session):
    violation = await _violation(db_session)
    await write_outbox_rows(db_session, violation.id, ["whatsapp"])
    await db_session.commit()

    worker = AlertOutboxWorker(
        AlertDispatcher([Recorder("telegram")]), session_factory=_factory(db_session)
    )
    report = await worker.drain_once()

    assert report["failed"] == 1
    row = (await db_session.execute(select(AlertOutbox))).scalars().one()
    await db_session.refresh(row)
    assert row.status == FAILED
    assert row.last_error == "not_configured"


async def test_the_wait_between_attempts_doubles_and_is_capped():
    assert retry_delay(1, base=10, cap=100) == 10
    assert retry_delay(2, base=10, cap=100) == 20
    assert retry_delay(3, base=10, cap=100) == 40
    assert retry_delay(9, base=10, cap=100) == 100


async def test_a_stalled_channel_costs_time_not_the_alert(monkeypatch):
    """The frame loop must not wait on a mail server, and the alert must not be dropped."""
    from app.camera.manager import CameraManager, _CameraEntry

    recorded: list[dict] = []

    async def fake_save(violation, *, alert_channels=()):
        recorded.append({"violation_id": violation.violation_id, "channels": list(alert_channels)})
        return violation.violation_id

    async def fake_log(**kwargs):
        return None

    monkeypatch.setattr("app.camera.manager.save_violation", fake_save)
    monkeypatch.setattr("app.camera.manager.record_alert_log", fake_log)
    monkeypatch.setattr(
        CameraManager,
        "_save_violation_frame",
        lambda self, loop, camera_id, frame: _frame(camera_id),
    )

    class FakeSource:
        async def release(self):
            return None

    # The worker's own loop is not what this test is about, and it must not reach the process
    # engine from a test's event loop: the row it would drain is asserted on in the outbox tests.
    async def idle(self) -> None:
        return None

    monkeypatch.setattr(AlertOutboxWorker, "run", idle)

    manager = CameraManager(type("D", (), {"detect": lambda self, frame: []})())
    manager._entries[1] = _CameraEntry(camera_id=1, source=FakeSource())
    stalled = Stalled()
    manager._dispatcher = AlertDispatcher([stalled])
    manager._alert_outbox = AlertOutboxWorker(manager._dispatcher)

    frame = np.zeros((32, 48, 3), dtype=np.uint8)
    await asyncio.wait_for(
        manager._handle_violations(manager._entries[1], [make_violation(7)], frame), timeout=1.0
    )

    # The violation was written with the channel it owes, and nothing was sent from the frame
    # loop: the row is the alert, and the worker sends it later.
    assert recorded == [{"violation_id": 7, "channels": ["email"]}]
    assert stalled.sent == 0
    await manager.stop()


async def _frame(camera_id: int) -> str:
    return f"camera_{camera_id}/violation.jpg"


async def test_the_worker_survives_a_failing_pass(monkeypatch):
    """One bad pass must not kill the worker that owes the next alert.

    This is the guarantee the old queue test carried - a handler that throws does not stop the
    next alert - restated against the worker that drains the outbox rows.
    """
    monkeypatch.setattr(settings, "ALERT_OUTBOX_POLL_SECONDS", 0.01)
    worker = AlertOutboxWorker(AlertDispatcher([]))
    calls = {"n": 0}

    async def boom(**kwargs):
        calls["n"] += 1
        raise RuntimeError("the pass blew up")

    monkeypatch.setattr(worker, "drain_once", boom)
    task = asyncio.create_task(worker.run())
    await asyncio.sleep(0.1)

    assert not task.done()
    assert calls["n"] >= 2

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
