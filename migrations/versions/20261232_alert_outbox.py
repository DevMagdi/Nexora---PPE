"""Alerts are owed in the database, not held in a queue in the process.

Revision ID: 20261232alertoutbox
Revises: 20261231rolecatalogue

An alert used to live in a bounded in-memory queue between the frame loop and the sender; a
slow channel filled it and the alert was dropped. This table is the alert: one row per
violation and channel, written in the same transaction as the violation, drained by a worker
with retries, backoff and a maximum attempt count.

The unique pair is what makes a retry safe: the same violation cannot owe the same channel
twice. ``violation_id`` cascades, so the retention sweep removes an alert with the violation it
belongs to and never leaves a row announcing something that is no longer there.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261232alertoutbox"
down_revision = "20261231rolecatalogue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alert_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "violation_id",
            sa.Integer(),
            sa.ForeignKey("violations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("channel", sa.String(50), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="6"),
        sa.Column(
            "next_attempt_at", sa.DateTime(), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("claimed_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(1000), nullable=True),
        sa.Column("last_error_detail", sa.String(1000), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint(
            "violation_id", "channel", name="uq_alert_outbox_violation_channel"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'sending', 'sent', 'failed')", name="ck_alert_outbox_status"
        ),
    )
    op.create_index("ix_alert_outbox_id", "alert_outbox", ["id"])
    op.create_index("ix_alert_outbox_violation_id", "alert_outbox", ["violation_id"])
    op.create_index("ix_alert_outbox_due", "alert_outbox", ["status", "next_attempt_at"])


def downgrade() -> None:
    op.drop_index("ix_alert_outbox_due", table_name="alert_outbox")
    op.drop_index("ix_alert_outbox_violation_id", table_name="alert_outbox")
    op.drop_index("ix_alert_outbox_id", table_name="alert_outbox")
    op.drop_table("alert_outbox")
