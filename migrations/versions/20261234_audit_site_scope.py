"""The audit trail carries the site an action happened on.

Revision ID: 20261234auditsite
Revises: 20261233violqueue

Additive and nullable. The column is written by ``add_audit_event`` from the action's own
site, the caller's explicit value, or the actor's site - in that order. Rows written before
this migration keep NULL and are treated as installation-wide; nothing is guessed for them.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261234auditsite"
down_revision = "20261233violqueue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("audit_logs") as batch:
        batch.add_column(sa.Column("site_id", sa.Integer(), nullable=True))
        batch.create_index("ix_audit_logs_site_id", ["site_id"])


def downgrade() -> None:
    with op.batch_alter_table("audit_logs") as batch:
        batch.drop_index("ix_audit_logs_site_id")
        batch.drop_column("site_id")
