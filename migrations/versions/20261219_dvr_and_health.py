"""DVR channel sources and camera health.

Revision ID: 20261219dvr
Revises: 20261218snd

Additive only. Existing cameras keep their URI, credentials, zones and rules; the new
columns stay NULL until a camera is configured as a DVR channel or a health check runs.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261219dvr"
down_revision = "20261218snd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("cameras") as batch:
        batch.add_column(sa.Column("dvr_vendor", sa.String(20), nullable=True))
        batch.add_column(sa.Column("dvr_channel", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("dvr_stream", sa.String(8), nullable=True))
        # A small lossless grayscale reference of the camera view, and the moment it was
        # taken. NULL means no reference yet; the manager stores one on first sight.
        batch.add_column(sa.Column("view_ref_jpeg", sa.LargeBinary(), nullable=True))
        batch.add_column(sa.Column("view_ref_at", sa.DateTime(), nullable=True))
        # Set when a detected view change invalidates the zones until a person confirms.
        batch.add_column(sa.Column("zones_stale_at", sa.DateTime(), nullable=True))

    # The zone a violation happened in, so the dashboard and the export can name the
    # area instead of only the camera.
    with op.batch_alter_table("violations") as batch:
        batch.add_column(sa.Column("zone", sa.String(100), nullable=True))

    op.create_table(
        "camera_health_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "camera_id",
            sa.Integer(),
            sa.ForeignKey("cameras.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("message", sa.String(500), nullable=False),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_camera_health_events_camera_id", "camera_health_events", ["camera_id"]
    )
    op.create_index("ix_camera_health_events_kind", "camera_health_events", ["kind"])
    op.create_index(
        "ix_camera_health_events_created_at", "camera_health_events", ["created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_camera_health_events_created_at", table_name="camera_health_events")
    op.drop_index("ix_camera_health_events_kind", table_name="camera_health_events")
    op.drop_index("ix_camera_health_events_camera_id", table_name="camera_health_events")
    op.drop_table("camera_health_events")
    with op.batch_alter_table("violations") as batch:
        batch.drop_column("zone")
    with op.batch_alter_table("cameras") as batch:
        batch.drop_column("zones_stale_at")
        batch.drop_column("view_ref_at")
        batch.drop_column("view_ref_jpeg")
        batch.drop_column("dvr_stream")
        batch.drop_column("dvr_channel")
        batch.drop_column("dvr_vendor")
