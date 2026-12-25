"""A retention setting records the approval it was applied under.

Revision ID: 20261230retapproval
Revises: 20261229portfolio

Additive and nullable. A setting with no approver is not acted on by the retention sweep, which
is what keeps a stored-but-unapproved change inert instead of destructive.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230retapproval"
down_revision = "20261229portfolio"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The frame cleanup asks "does this file still have a row" in chunks; without an index
    # that is a sequential scan of the violations table for every chunk.
    op.create_index("ix_violations_frame_path", "violations", ["frame_path"])
    with op.batch_alter_table("retention_settings") as batch:
        batch.add_column(sa.Column("approval_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("approved_by", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("approved_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_index("ix_violations_frame_path", table_name="violations")
    with op.batch_alter_table("retention_settings") as batch:
        batch.drop_column("approved_at")
        batch.drop_column("approved_by")
        batch.drop_column("approval_id")
