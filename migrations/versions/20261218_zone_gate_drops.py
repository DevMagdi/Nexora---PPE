"""Count the PPE detections the work-zone gate discards, per camera and per minute.

Revision ID: 20261218zonegate
Revises: 20261222reasoncodes

Additive: one new table. Nothing existing changes, and a database that never writes to it
reads zero dropped detections, which is the truth for an installation with no zones.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261218zonegate"
down_revision = "20261222reasoncodes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "zone_gate_drops",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "camera_id",
            sa.Integer(),
            sa.ForeignKey("cameras.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("bucket", sa.DateTime(), nullable=False),
        sa.Column("dropped", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("camera_id", "bucket", name="uq_zone_gate_drops_camera_bucket"),
    )
    op.create_index("ix_zone_gate_drops_camera_id", "zone_gate_drops", ["camera_id"])
    op.create_index("ix_zone_gate_drops_bucket", "zone_gate_drops", ["bucket"])


def downgrade() -> None:
    op.drop_index("ix_zone_gate_drops_bucket", table_name="zone_gate_drops")
    op.drop_index("ix_zone_gate_drops_camera_id", table_name="zone_gate_drops")
    op.drop_table("zone_gate_drops")
