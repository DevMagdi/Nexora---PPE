#!/usr/bin/env python3
"""Void escalations that handed a violation to a role with nobody in it.

    python scripts/reconcile_orphaned_escalations.py            # report only
    python scripts/reconcile_orphaned_escalations.py --apply    # correct them

Before the sweep resolved an eligible holder it moved every overdue violation exactly one role
up and assumed somebody was standing there. Where the target role had no eligible account - a
zone-confined role whose accounts carry no zone is the case that bit us - the violation left
everybody's queue while keeping an owner role and an escalation timestamp: it looked handled and
nobody could open it.

This script finds those rows, writes an audit entry that says what was found and why it is being
undone, and only then clears the escalation so the sweep can resolve a real holder. The original
`violation.escalated` entries are left alone: the record shows that the escalation happened, that
it was wrong, and that it was corrected. Editing history to look tidier is how a trail stops
being evidence.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import select

from app.core.logging import get_logger
from app.core.roles import ROLE_LABELS, normalise_role
from app.db.audit import add_audit_event
from app.db.models import Violation
from app.db.session import AsyncSessionLocal
from app.escalation_job import _has_eligible_holder

logger = get_logger(__name__)


async def collect_orphans(session) -> tuple[list[tuple[Violation, str]], int]:
    """Every open, escalated violation whose target role has nobody eligible, and the total."""
    rows = (
        (
            await session.execute(
                select(Violation)
                .where(
                    Violation.resolved_at.is_(None),
                    Violation.escalated_at.is_not(None),
                )
                .order_by(Violation.id.asc())
            )
        )
        .scalars()
        .all()
    )

    orphans: list[tuple[Violation, str]] = []
    for violation in rows:
        target = normalise_role(violation.escalated_to_role or violation.responsible_role)
        if not target:
            continue
        if await _has_eligible_holder(session, target, violation):
            continue
        orphans.append((violation, target))
    return orphans, len(rows)


async def void_orphans(session, orphans: list[tuple[Violation, str]]) -> None:
    """Write the correction, then clear the escalation. Never the other way round."""
    for violation, target in orphans:
        await add_audit_event(
            session,
            "violation.escalation_voided",
            # The sweep is machinery, so the entry names no actor - the same convention the
            # escalation it undoes uses.
            actor_user_id=None,
            target_type="violation",
            target_id=violation.id,
            details={
                "reason": (
                    "the role this violation was escalated to has no active account that can "
                    "see it, so it was visible to nobody; the escalation is voided and the "
                    "sweep will resolve a role that has an eligible holder"
                ),
                "escalated_to_role": target,
                "escalated_to_role_label": ROLE_LABELS.get(target, target),
                "escalated_at": (
                    violation.escalated_at.isoformat() if violation.escalated_at else None
                ),
                "due_at": violation.due_at.isoformat() if violation.due_at else None,
            },
        )
        violation.escalated_at = None
        violation.escalated_to_role = None
    await session.commit()


async def main(apply: bool) -> int:
    async with AsyncSessionLocal() as session:
        orphans, total = await collect_orphans(session)

        if not orphans:
            print(f"no orphaned escalations among {total} escalated, open violations")
            return 0

        print(f"{len(orphans)} escalation(s) point at a role with no eligible holder:")
        for violation, target in orphans:
            print(
                f"  violation {violation.id} ({violation.violation_type}) at "
                f"{ROLE_LABELS.get(target, target)} ({target}), "
                f"escalated {violation.escalated_at:%Y-%m-%d %H:%M}"
            )

        if not apply:
            print("report only; pass --apply to void these escalations and let the sweep redo them")
            return 0

        await void_orphans(session, orphans)
        print(f"voided {len(orphans)} escalation(s); the sweep will resolve them on its next pass")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write the audit entries and clear the escalations (default: report only)",
    )
    sys.exit(asyncio.run(main(parser.parse_args().apply)))
