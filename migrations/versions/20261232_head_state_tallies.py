"""Count workers' head states per camera and per hour, including the uncertain ones.

Revision ID: 20261232headstate
Revises: 20261232alertoutbox

Additive: one new table and its two indexes. Nothing existing is altered, no stored violation
changes meaning, and an installation that never writes a sample reads no head states at all -
which is the truth for a database that predates the rule. The three counts are separate
columns so a report cannot add an uncertain head to the helmet count by accident.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261232headstate"
down_revision = "20261232alertoutbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "head_state_tallies",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "camera_id",
            sa.Integer(),
            sa.ForeignKey("cameras.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("bucket_start", sa.DateTime(), nullable=False),
        sa.Column("helmet", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("no_helmet", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("uncertain", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("camera_id", "bucket_start", name="uq_head_state_tally_bucket"),
    )
    op.create_index("ix_head_state_tallies_camera_id", "head_state_tallies", ["camera_id"])
    op.create_index("ix_head_state_tallies_bucket_start", "head_state_tallies", ["bucket_start"])


def downgrade() -> None:
    op.drop_index("ix_head_state_tallies_bucket_start", table_name="head_state_tallies")
    op.drop_index("ix_head_state_tallies_camera_id", table_name="head_state_tallies")
    op.drop_table("head_state_tallies")
