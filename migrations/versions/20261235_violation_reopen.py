"""A closed violation can be reopened without losing its closure record.

Revision ID: 20261235reopen
Revises: 20261234auditsite

Additive and nullable, plus a JSON list that defaults to empty. ``closure_history`` receives the
closure a reopen lifts, so the live closure columns can be cleared for the next cycle without
the earlier closure disappearing from the row.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261235reopen"
down_revision = "20261234auditsite"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("violations") as batch:
        batch.add_column(sa.Column("reopened_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("reopened_by", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("reopen_reason", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("closure_history", sa.JSON(), nullable=False, server_default="[]")
        )


def downgrade() -> None:
    with op.batch_alter_table("violations") as batch:
        batch.drop_column("closure_history")
        batch.drop_column("reopen_reason")
        batch.drop_column("reopened_by")
        batch.drop_column("reopened_at")
