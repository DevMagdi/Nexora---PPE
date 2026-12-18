"""Count the alerts the repeat rules hold back, per camera, rule, reason and minute.

Revision ID: 20261218alertsupp
Revises: 20261218zonegate

Additive: one new table. An installation that never suppresses anything reads zero, which is
the truth for a site whose cameras raise one alert per incident and no more.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261218alertsupp"
down_revision = "20261218zonegate"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alert_suppressions",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "camera_id",
            sa.Integer(),
            sa.ForeignKey("cameras.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rule", sa.String(length=50), nullable=False),
        sa.Column("reason", sa.String(length=20), nullable=False),
        sa.Column("bucket", sa.DateTime(), nullable=False),
        sa.Column("suppressed", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint(
            "camera_id",
            "rule",
            "reason",
            "bucket",
            name="uq_alert_suppressions_camera_rule_reason_bucket",
        ),
    )
    op.create_index("ix_alert_suppressions_camera_id", "alert_suppressions", ["camera_id"])
    op.create_index("ix_alert_suppressions_bucket", "alert_suppressions", ["bucket"])


def downgrade() -> None:
    op.drop_index("ix_alert_suppressions_bucket", table_name="alert_suppressions")
    op.drop_index("ix_alert_suppressions_camera_id", table_name="alert_suppressions")
    op.drop_table("alert_suppressions")
