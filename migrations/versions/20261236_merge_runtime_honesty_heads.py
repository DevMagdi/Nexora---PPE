"""Merge the two chains that branched off 20261233violqueue.

Revision ID: 20261236mergeheads
Revises: 20261235suppviol, 20261235reopen

This is a graph merge, not a schema change: it carries no operations on either side. Two
batches added a revision on top of 20261233violqueue at the same time - the inference
counters and the audit/site one - and each of those files is valid on its own, so git saw
nothing to complain about while ``alembic upgrade head`` would refuse to run with two heads.
The application applies exactly that command at startup, so without this the deployment does
not boot.

A merge revision is the one shape that survives either landing order: whichever chain arrives
second, head resolves to this revision, and its empty upgrade leaves the schema exactly as the
two chains left it. A merge revision has no ``down_revision`` rewrite to undo, so a downgrade
walks back into one of the two chains; the empty ``downgrade`` here is what makes that a
no-op rather than an attempt to unwind a merge point.
"""

from __future__ import annotations

revision = "20261236mergeheads"
down_revision = ("20261235suppviol", "20261235reopen")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Nothing to do: the two chains already describe the schema."""


def downgrade() -> None:
    """Nothing to undo: a merge point is not a change."""
