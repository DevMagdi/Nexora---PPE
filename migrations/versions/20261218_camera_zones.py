"""Give a camera work zones, and make an unzoned camera a deliberate choice.

Revision ID: 20261218zones
Revises: 20261217role

Alerts used to be frame-global: any bare head anywhere in view was a violation, which
means visitors, drivers and passers-by all raised alerts. A plant switches that off.
Zones fix it, and this migration adds the storage plus the per-camera policy:

- new cameras default to zone_mode = "silent": no zone, no alert;
- cameras that already exist are grandfathered to "whole_frame" so nothing goes dark
  without the operator seeing it. The UI is expected to mark those cameras as unzoned.

Polygons are stored normalized (0..1) so a resolution change cannot silently move a
zone onto the wrong part of the scene.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261218zones"
down_revision = "20261217role"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "camera_zones",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "camera_id",
            sa.Integer(),
            sa.ForeignKey("cameras.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("polygon", sa.JSON(), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("kind IN ('work', 'ignore')", name="ck_camera_zones_kind"),
    )
    op.create_index("ix_camera_zones_id", "camera_zones", ["id"])
    op.create_index("ix_camera_zones_camera_id", "camera_zones", ["camera_id"])

    # Batch mode so the same migration runs on SQLite (the test suite) and PostgreSQL:
    # SQLite cannot ALTER a constraint outside a copy-and-move rebuild.
    with op.batch_alter_table("cameras") as batch:
        batch.add_column(
            sa.Column("zone_mode", sa.String(length=16), nullable=False, server_default="silent")
        )
        batch.create_check_constraint(
            "ck_cameras_zone_mode", "zone_mode IN ('silent', 'whole_frame')"
        )
    # Grandfather what exists: it alerted on the whole frame until today and must not
    # silently stop. New rows take the server default, which is "silent".
    op.execute("UPDATE cameras SET zone_mode = 'whole_frame'")


def downgrade() -> None:
    with op.batch_alter_table("cameras") as batch:
        batch.drop_constraint("ck_cameras_zone_mode", type_="check")
        batch.drop_column("zone_mode")
    op.drop_index("ix_camera_zones_camera_id", table_name="camera_zones")
    op.drop_index("ix_camera_zones_id", table_name="camera_zones")
    op.drop_table("camera_zones")
