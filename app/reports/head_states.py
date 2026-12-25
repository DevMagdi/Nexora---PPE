"""The one query and the one arithmetic behind every head-state figure the product shows.

Three consumers ask the same question - the dashboard, the shift report and the export - and
the answer has to be identical in all three: heads the checkpoint supports as helmeted, heads
with explicit negative evidence, and heads nobody could read. The third is reported beside the
first two and never inside them, and that rule lives in one place,
``app.core.head_state.HeadSummary``. This module only fetches the rows for a window.

The counts are samples, one per camera per minute, not unique workers: the product does not
identify people, and a figure that implied it did would not survive the first question an
inspector asks.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.head_state import HeadSummary, summarise_tallies
from app.db.models import HeadStateTally


@dataclass(frozen=True)
class HeadStateWindow:
    """A window's head-state counts, plus how many samples the counts came from."""

    summary: HeadSummary
    samples: int

    def as_dict(self) -> dict:
        return {**self.summary.as_dict(), "samples": self.samples}


def _window(camera_ids: Sequence[int], start: datetime, end: datetime):
    return (
        HeadStateTally.camera_id.in_(list(camera_ids)),
        HeadStateTally.bucket_start >= start,
        HeadStateTally.bucket_start < end,
    )


async def head_state_window(
    db: AsyncSession,
    camera_ids: Sequence[int],
    start: datetime,
    end: datetime,
) -> HeadStateWindow:
    """Sum every stored sample for these cameras between two instants."""
    if not camera_ids:
        return HeadStateWindow(HeadSummary(), 0)
    rows = (
        await db.execute(
            select(
                HeadStateTally.helmet,
                HeadStateTally.no_helmet,
                HeadStateTally.uncertain,
            ).where(*_window(camera_ids, start, end))
        )
    ).all()
    return HeadStateWindow(summarise_tallies(rows), len(rows))


async def head_state_rows(
    db: AsyncSession,
    camera_ids: Sequence[int],
    start: datetime,
    end: datetime,
) -> list:
    """The same window as one row per camera per hour, for the export."""
    if not camera_ids:
        return []
    return (
        await db.execute(
            select(
                HeadStateTally.camera_id,
                HeadStateTally.bucket_start,
                HeadStateTally.helmet,
                HeadStateTally.no_helmet,
                HeadStateTally.uncertain,
            )
            .where(*_window(camera_ids, start, end))
            .order_by(HeadStateTally.bucket_start, HeadStateTally.camera_id)
        )
    ).all()


__all__ = ["HeadStateWindow", "head_state_rows", "head_state_window"]
