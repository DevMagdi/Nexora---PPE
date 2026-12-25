"""The queue and the dashboard both ask for the rows nobody has closed.

Revision ID: 20261233violqueue
Revises: 20261232violifecycle

Every count on the supervisor's queue and on the dashboard filters on ``resolved_at IS NULL``,
and until now that column had no index at all: the plan was a sequential scan of the whole
violations table, growing with the site's history rather than with the work outstanding. On a
table of two hundred thousand rows that is still under a second, which is why it was invisible;
on a plant that has been running for two years it is the difference between a screen and a
spinner.

Additive and reversible. Building it on a live database takes a share lock, not an exclusive
one, so reads continue while it builds.
"""

from __future__ import annotations

from alembic import op

revision = "20261233violqueue"
down_revision = "20261232violifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_violations_resolved_at", "violations", ["resolved_at"])


def downgrade() -> None:
    op.drop_index("ix_violations_resolved_at", table_name="violations")
