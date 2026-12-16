"""Per-alert-type sound settings, overridable per site and per camera.

Revision ID: 20261218snd
Revises: 20261218zones

Purely additive: a deployment that upgrades and changes nothing keeps the
built-in default sound for every alert type, because the table starts empty and
the resolver falls back to ``app/core/alert_sounds.py``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261218snd"
down_revision = "20261218zones"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alert_sound_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("scope", sa.String(length=10), nullable=False),
        sa.Column("site_id", sa.Integer(), nullable=True),
        sa.Column("camera_id", sa.Integer(), nullable=True),
        sa.Column("alert_type", sa.String(length=50), nullable=False),
        sa.Column("sound", sa.String(length=30), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by_user_id", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("scope IN ('default', 'site', 'camera')", name="ck_alert_sound_scope"),
        sa.CheckConstraint(
            "(scope = 'default' AND site_id IS NULL AND camera_id IS NULL)"
            " OR (scope = 'site' AND site_id IS NOT NULL AND camera_id IS NULL)"
            " OR (scope = 'camera' AND camera_id IS NOT NULL AND site_id IS NULL)",
            name="ck_alert_sound_target",
        ),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "scope", "site_id", "camera_id", "alert_type", name="uq_alert_sound_target"
        ),
    )
    op.create_index("ix_alert_sound_type", "alert_sound_settings", ["alert_type"])


def downgrade() -> None:
    op.drop_index("ix_alert_sound_type", table_name="alert_sound_settings")
    op.drop_table("alert_sound_settings")
