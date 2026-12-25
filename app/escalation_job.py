"""The sweep that makes "overdue" mean something.

A due time nobody enforces is a suggestion, and a screen that paints a row red for three days
is a screen people learn to ignore. This module turns a passed due time into a change of owner:
the violation moves one role up the site's chain, the person who was holding it stops holding
it, and the move is written in the audit trail with the state before and after.

Three rules hold it up.

* **Exactly once.** The escalation is a conditional UPDATE - ``escalated_at IS NULL`` and
  ``resolved_at IS NULL`` in the WHERE clause - and only the writer whose UPDATE reports one
  row appends the audit entry. Two API workers racing, or a sweep racing a supervisor closing
  the row, cannot both escalate it, and neither can escalate one that was just closed.
* **Never an alert channel.** Nothing is sent from here. A new notification channel would be
  another thing that can be muted, filtered or ignored; ownership cannot be, because the row
  leaves the queue of the person who did not act.
* **Only what is owed.** A row that is closed, or that has already been escalated, is not
  selected at all.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from sqlalchemy import func, select, update

from app.core.config import settings
from app.core.escalation_conditions import blocked_condition, holder_exists
from app.core.logging import get_logger
from app.core.roles import ROLE_LABELS, normalise_role
from app.core.violation_lifecycle import (
    STARTING_ROLE,
    due_at_for,
    minutes_overdue,
    next_role_up,
    severity_for,
    status_of,
)
from app.db.audit import add_audit_event
from app.db.models import Camera, Violation, utc_now

logger = get_logger(__name__)

# One pass reads at most this many rows: small enough that a crash repeats a few rather than a
# shift's worth, large enough that a busy plant is not a round trip per violation.
BATCH_SIZE = 200
# How many escalations go into one transaction. This number is a lock budget, not a taste:
# every audit row appended takes a row lock on the chain head, and the lock is held until the
# commit. Committing per pass would hold it for the whole pass - long enough, on a slow
# database, to stall every other writer in the product behind a sweep nobody is watching.
COMMIT_EVERY = 25
# A pass slower than this is reported. The sweep is not allowed to be quiet about taking
# seconds, because everything that writes waits behind its audit lock while it runs.
SLOW_PASS_MS = 1_000


async def _fill_missing_due_times(session) -> int:
    """Give a row that carries no due time the one its rule implies.

    Only rows written before the column existed, or by a path that bypassed the ORM, land
    here. The migration backfills the rest; this keeps the sweep honest on a database that was
    written to by hand.
    """
    rows = (
        (
            await session.execute(
                select(Violation).where(Violation.due_at.is_(None)).limit(BATCH_SIZE)
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        severity = row.severity or severity_for(row.violation_type)
        row.severity = severity
        row.due_at = due_at_for(severity, row.timestamp or utc_now())
    if rows:
        await session.flush()
    return len(rows)


async def _has_eligible_holder(session, role: str, violation: Violation) -> bool:
    """Is there at least one active account that could see and close this violation?

    The predicates live in ``app.core.escalation_conditions`` because the sweep is not the only
    caller any more: the queue counts the same rows to show the site administrator what is stuck,
    and a second hand-written copy of "eligible" is how the two would come to disagree. This
    function is the single-row form of the same question.
    """
    statement = (
        select(holder_exists(normalise_role(role)))
        .select_from(Violation)
        .join(Camera, Camera.id == Violation.camera_id)
        .where(Violation.id == violation.id)
    )
    # The scalar, not the row: ``first()`` returns (False,) for a row that exists and is not a
    # holder, and a tuple is not None - which read every empty role as a role with somebody in
    # it. That is the defect this whole module is about, in one line.
    return bool((await session.execute(statement)).scalar())


async def _next_role_with_a_holder(
    session, from_role: str, violation: Violation
) -> tuple[str | None, list[str]]:
    """The next role up the chain that has an eligible holder, and the empty roles passed over.

    Walks the site chain rather than taking one step, so an empty role cannot swallow a
    violation. Returns (None, skipped) when no role above this one has anybody in it: the row
    stays where it is, still visible to whoever can see it today, rather than moving to nobody.
    """
    skipped: list[str] = []
    candidate = next_role_up(from_role)
    while candidate is not None:
        if await _has_eligible_holder(session, candidate, violation):
            return candidate, skipped
        skipped.append(candidate)
        candidate = next_role_up(candidate)
    return None, skipped


async def _escalate_row(session, violation: Violation, moment: datetime) -> dict | None:
    """Move one violation up the chain, or return None when another writer got there first."""
    from_role = normalise_role(violation.responsible_role) or STARTING_ROLE
    to_role, skipped_roles = await _next_role_with_a_holder(session, from_role, violation)
    if to_role is None:
        # Nobody above this role can act on it. Leaving it where it is keeps it visible; moving
        # it to an empty role would hide it behind a role name. The caller reports the condition.
        return None
    due_at = violation.due_at or due_at_for(
        violation.severity or severity_for(violation.violation_type), violation.timestamp
    )
    before = dict(
        status=status_of(violation.acknowledged_at, violation.resolved_at),
        responsible_role=from_role,
        owner_user_id=violation.owner_user_id,
        escalated_at=None,
        escalated_to_role=None,
    )
    after = dict(
        status=status_of(violation.acknowledged_at, violation.resolved_at),
        responsible_role=to_role,
        owner_user_id=violation.owner_user_id,
        escalated_at=moment.isoformat(),
        escalated_to_role=to_role,
    )
    # Ownership moves, and the move is the write: whoever held it no longer does. A named owner
    # is cleared rather than kept, because "owned by a person who has not acted" is the state
    # this sweep exists to end.
    result = await session.execute(
        update(Violation)
        .where(
            Violation.id == violation.id,
            Violation.escalated_at.is_(None),
            Violation.resolved_at.is_(None),
        )
        .values(
            escalated_at=moment,
            escalated_to_role=to_role,
            responsible_role=to_role,
            # The owner stays on the record. Escalation widens who may act on a violation; it does
            # not erase who had it, and a supervisor whose name vanished from an incident they
            # acknowledged is a person who stops acknowledging anything.
            due_at=due_at,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        return None
    at_top = to_role == from_role
    await add_audit_event(
        session,
        "violation.escalated",
        # The sweep is machinery, not a person. The audit row says so by naming no actor
        # rather than by attributing a decision to whoever happened to be signed in.
        actor_user_id=None,
        target_type="violation",
        target_id=violation.id,
        details={
            "camera_id": violation.camera_id,
            "reason": (
                "due time passed with the violation still open and it is already with the "
                "highest role in the site's chain"
                if at_top
                else "due time passed with the violation still open"
            ),
            "due_at": due_at.isoformat() if due_at else None,
            "minutes_overdue": minutes_overdue(due_at, moment),
            "to_role_label": ROLE_LABELS.get(to_role, to_role),
            # Recorded, not silently skipped: a row that had to climb past an empty role is a
            # staffing fact about the site, and the audit trail is where it stays legible.
            "skipped_roles": skipped_roles,
            "skipped_roles_labels": [ROLE_LABELS.get(role, role) for role in skipped_roles],
            "before": before,
            "after": after,
        },
    )
    return {
        "violation_id": violation.id,
        "from_role": from_role,
        "to_role": to_role,
        "skipped_roles": skipped_roles,
        "minutes_overdue": minutes_overdue(due_at, moment),
    }


async def escalate_once(session=None, *, now: datetime | None = None) -> list[dict]:
    """One pass over everything that is owed and not yet escalated. Returns what moved."""
    from app.db.session import AsyncSessionLocal

    moment = now or utc_now()
    if session is not None:
        return await _sweep(session, moment=moment)
    async with AsyncSessionLocal() as opened:
        return await _sweep(opened, moment=moment)


async def _sweep(session, *, moment: datetime) -> list[dict]:
    await _fill_missing_due_times(session)
    owed = (
        Violation.resolved_at.is_(None),
        # The fill above runs first and flushes, so every row in scope now has a due time; a row
        # that still has none is not a row this sweep can judge.
        Violation.escalated_at.is_(None),
        # Acknowledged rows are not escalated: a human has taken the incident, and moving it
        # away from them is not escalation, it is interference. A row somebody took and did not
        # finish is a different failure, and it is surfaced as its own condition rather than by
        # reassigning the row out from under them.
        Violation.acknowledged_at.is_(None),
        Violation.due_at.is_not(None),
        Violation.due_at < moment,
    )
    # Rows with nowhere to go are excluded from the batch rather than skipped inside it. The
    # batch is ordered by due time and capped: a row that cannot move would sit at its head for
    # ever, and two hundred of them would stop every other row at that site from escalating.
    # "Nobody above this role exists" is a configuration error, so it is counted, logged and
    # shown to the site administrator - not silently retried every pass.
    blocked = blocked_condition()
    blocked_count = (
        await session.execute(
            select(func.count(Violation.id))
            .select_from(Violation)
            .join(Camera, Camera.id == Violation.camera_id)
            .where(*owed, blocked)
        )
    ).scalar_one()
    if blocked_count:
        logger.warning(
            "Escalation pass: %d violation(s) are past due with no eligible role above them; "
            "they are left where they are and excluded from this batch. Somebody has to fill "
            "the empty role at that site.",
            blocked_count,
        )
    rows = (
        (
            await session.execute(
                select(Violation)
                .join(Camera, Camera.id == Violation.camera_id)
                .where(*owed, ~blocked)
                .order_by(Violation.due_at.asc())
                .limit(BATCH_SIZE)
            )
        )
        .scalars()
        .all()
    )
    started = time.monotonic()
    report: list[dict] = []
    for violation in rows:
        moved = await _escalate_row(session, violation, moment)
        if moved is None:
            continue
        report.append(moved)
        if len(report) % COMMIT_EVERY == 0:
            await session.commit()
    if report:
        await session.commit()
        took_ms = int((time.monotonic() - started) * 1000)
        message = (
            "Escalation pass: %d violation(s) moved up the site's chain (oldest overdue %d min)"
        )
        arguments = (len(report), max(item["minutes_overdue"] for item in report))
        if took_ms >= SLOW_PASS_MS:
            logger.warning(message + " in %d ms", *arguments, took_ms)
        else:
            logger.info(message + " in %d ms", *arguments, took_ms)
    return report


async def sweep_loop() -> None:
    """The scheduler. Runs the pass, sleeps, repeats, and never dies on one bad pass."""
    interval = max(settings.VIOLATION_ESCALATION_INTERVAL_MINUTES, 1) * 60
    while True:
        if settings.VIOLATION_ESCALATION_ENABLED:
            try:
                await escalate_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # a failed pass must not stop the next one
                logger.warning("Escalation pass failed (%s)", type(exc).__name__)
        await asyncio.sleep(interval)
