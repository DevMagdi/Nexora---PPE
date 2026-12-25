"""Every alert is owed until it is delivered.

An alert used to sit in a bounded queue in the process between the frame loop and the sender.
A channel that was slow filled that queue, and the alert it could not hold was dropped -
recorded as a failure, and gone. A site whose mail server stalled lost the notice that a worker
had no helmet, and nothing ever tried again.

An alert is a row now. It is written in the same transaction as the violation it belongs to, so
either both are stored or neither is, and a restart, a crash or a slow channel cannot lose it.
A worker drains the rows: one attempt per row per pass, the wait between attempts doubling, a
maximum number of attempts after which the row is marked failed for good and says why. The row
is unique per violation and channel, so a retry cannot send the same alert twice, and a row that
has been sent is terminal.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import func, select, update

from app.alerts.dispatcher import AlertDispatcher
from app.alerts.reasons import NOT_CONFIGURED
from app.core.config import settings
from app.core.log_redaction import redact
from app.core.logging import get_logger
from app.core.violation_checker import ViolationEvent
from app.db.models import AlertOutbox, Violation, utc_now

logger = get_logger(__name__)

PENDING = "pending"
SENDING = "sending"
SENT = "sent"
FAILED = "failed"
STATUSES: tuple[str, ...] = (PENDING, SENDING, SENT, FAILED)


def retry_delay(attempts: int, *, base: float | None = None, cap: float | None = None) -> float:
    """How long to wait after the attempt that just failed.

    Doubling, so a channel that is down for an hour is asked twice at the start and then a few
    times an hour rather than every two seconds, and capped so a channel that comes back is not
    waiting a day for the next try.
    """
    base = settings.ALERT_RETRY_BACKOFF_SECONDS if base is None else base
    cap = settings.ALERT_RETRY_BACKOFF_MAX_SECONDS if cap is None else cap
    if base <= 0:
        return 0.0
    return float(min(base * (2 ** max(0, attempts - 1)), cap))


async def write_outbox_rows(
    session,
    violation_id: int | None,
    channels,
    *,
    now: datetime | None = None,
    max_attempts: int | None = None,
) -> int:
    """Write one alert per channel for this violation, in the caller's transaction.

    The caller is the writer of the violation itself, and it commits both together: an alert
    that outlives its violation is a message about nothing, and a violation whose alert was
    never written is a person who was never told.
    """
    if violation_id is None or not channels:
        return 0
    moment = now or utc_now()
    attempts = max_attempts if max_attempts is not None else settings.ALERT_MAX_ATTEMPTS
    existing = set(
        (
            await session.execute(
                select(AlertOutbox.channel).where(AlertOutbox.violation_id == violation_id)
            )
        )
        .scalars()
        .all()
    )
    written = 0
    for channel in dict.fromkeys(channels):
        if channel in existing:
            # A duplicate enqueue of the same violation is the same alert, not a second one.
            continue
        session.add(
            AlertOutbox(
                violation_id=violation_id,
                channel=channel,
                status=PENDING,
                attempts=0,
                max_attempts=max(1, int(attempts)),
                next_attempt_at=moment,
                created_at=moment,
                updated_at=moment,
            )
        )
        written += 1
    return written


class AlertOutboxWorker:
    """Drains the owed alerts, one channel at a time, until the manager stops.

    One worker per process: it claims a row with a conditional update before sending it, so two
    passes - a wake and the poll, or a restart overlapping its predecessor - cannot both send
    the same alert. A claim left behind by a process that died is taken back once its lease
    expires.
    """

    def __init__(self, dispatcher: AlertDispatcher, *, session_factory=None) -> None:
        self._dispatcher = dispatcher
        self._session_factory = session_factory
        self._wake = asyncio.Event()
        # Alerts still owed after the last pass. Read by the health snapshot: a number that
        # grows is a channel that has been failing for a while.
        self.pending = 0

    @property
    def dispatcher(self) -> AlertDispatcher:
        return self._dispatcher

    def channels(self) -> list[str]:
        """The channels an alert is owed to: one row each, in the order they are configured."""
        return self._dispatcher.channels

    def wake(self) -> None:
        """There is something to send now; do not wait for the next poll."""
        self._wake.set()

    def _factory(self):
        if self._session_factory is not None:
            return self._session_factory
        from app.db.session import AsyncSessionLocal

        return AsyncSessionLocal

    async def drain_once(self, *, now: datetime | None = None) -> dict:
        """One pass over the rows that are due. Returns what it did, for the tests and the log."""
        moment = now or utc_now()
        report = {"claimed": 0, "sent": 0, "retried": 0, "failed": 0, "skipped": 0}
        batch = max(1, settings.ALERT_OUTBOX_BATCH)
        lease = max(1.0, settings.ALERT_OUTBOX_CLAIM_LEASE_SECONDS)
        async with self._factory()() as session:
            # A row a dead process claimed is owed again once the lease it took has run out.
            await session.execute(
                update(AlertOutbox)
                .where(
                    AlertOutbox.status == SENDING,
                    AlertOutbox.claimed_at.is_not(None),
                    AlertOutbox.claimed_at < moment - timedelta(seconds=lease),
                )
                .values(status=PENDING, claimed_at=None, updated_at=moment)
            )
            await session.commit()
            due = (
                (
                    await session.execute(
                        select(AlertOutbox.id)
                        .where(
                            AlertOutbox.status == PENDING,
                            AlertOutbox.next_attempt_at <= moment,
                        )
                        .order_by(AlertOutbox.id)
                        .limit(batch)
                    )
                )
                .scalars()
                .all()
            )
            for row_id in due:
                claimed = await session.execute(
                    update(AlertOutbox)
                    .where(AlertOutbox.id == row_id, AlertOutbox.status == PENDING)
                    .values(
                        status=SENDING,
                        claimed_at=moment,
                        attempts=AlertOutbox.attempts + 1,
                        updated_at=moment,
                    )
                )
                await session.commit()
                if claimed.rowcount != 1:
                    # Somebody else is sending it. Not ours, and not a failure.
                    report["skipped"] += 1
                    continue
                report["claimed"] += 1
                row = await session.get(AlertOutbox, row_id)
                await self._send_row(session, row, moment=moment, report=report)
            self.pending = int(
                await session.scalar(
                    select(func.count(AlertOutbox.id)).where(
                        AlertOutbox.status.in_((PENDING, SENDING))
                    )
                )
                or 0
            )
        if report["claimed"]:
            logger.info(
                "Alert outbox: %d owed alert(s) attempted, %d sent, %d to retry, %d failed",
                report["claimed"],
                report["sent"],
                report["retried"],
                report["failed"],
            )
        return report

    async def _send_row(self, session, row: AlertOutbox, *, moment: datetime, report: dict) -> None:
        handler = self._dispatcher.handler_for(row.channel)
        if handler is None:
            # The channel this alert was owed to is no longer configured. The row is kept and
            # marked failed: the failure screen then says an alert reached nobody, instead of
            # the row disappearing as if it had been delivered.
            # No handler will ever appear for it in this pass, so it is not owed again: the
            # row is finished now and says why, rather than waiting out five more attempts.
            row.attempts = row.max_attempts
            await self._finish(
                session,
                row,
                moment=moment,
                delivered=False,
                reason=NOT_CONFIGURED,
                detail=f"No {row.channel} channel is configured on this installation",
            )
            report["failed"] += 1
            return

        violation = await session.get(Violation, row.violation_id)
        if violation is None:
            # The violation is gone (the retention sweep removes a violation with its alerts),
            # so there is nothing left to announce and nothing to keep.
            await session.delete(row)
            await session.commit()
            report["skipped"] += 1
            return

        event = ViolationEvent(
            camera_id=violation.camera_id,
            violation_type=violation.violation_type,
            confidence=violation.confidence,
            frame_path=violation.frame_path,
            violation_id=violation.id,
            zone=violation.zone,
            occurred_at=violation.timestamp,
        )
        delivered, reason, detail = await self._dispatcher.deliver_once(handler, event)
        await self._finish(
            session, row, moment=moment, delivered=delivered, reason=reason, detail=detail
        )
        if delivered:
            report["sent"] += 1
        elif row.status == FAILED:
            report["failed"] += 1
        else:
            report["retried"] += 1

    async def _finish(
        self,
        session,
        row: AlertOutbox,
        *,
        moment: datetime,
        delivered: bool,
        reason: str | None,
        detail: str | None,
    ) -> None:
        """Record how the attempt ended: delivered, owed again later, or failed for good."""
        row.last_error = reason
        row.last_error_detail = redact(detail) if detail else None
        row.updated_at = moment
        row.claimed_at = None
        if delivered:
            row.status = SENT
            row.sent_at = moment
        elif row.attempts >= row.max_attempts:
            # Tried the number of times the installation allows: this alert is not going to
            # arrive, and a worker that keeps trying would hide that behind a busy queue.
            row.status = FAILED
            logger.error(
                "Alert outbox: violation %s on %s failed after %d attempt(s) (%s)",
                row.violation_id,
                row.channel,
                row.attempts,
                reason,
            )
        else:
            row.status = PENDING
            row.next_attempt_at = moment + timedelta(seconds=retry_delay(row.attempts))
            logger.warning(
                "Alert outbox: violation %s on %s failed on attempt %d/%d (%s); retrying in %.0fs",
                row.violation_id,
                row.channel,
                row.attempts,
                row.max_attempts,
                reason,
                retry_delay(row.attempts),
            )
        await session.commit()

    async def run(self) -> None:
        """The loop the manager owns: drain, wait to be woken or for the poll, drain again."""
        while True:
            try:
                await self.drain_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # one bad pass must not stop the next
                logger.warning("Alert outbox pass failed (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(
                    self._wake.wait(), timeout=max(0.05, settings.ALERT_OUTBOX_POLL_SECONDS)
                )
            except TimeoutError:
                pass
            finally:
                self._wake.clear()
