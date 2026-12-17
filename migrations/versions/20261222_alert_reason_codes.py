"""Alert failures carry a reason code and the handler's own sentence beside it.

Revision ID: 20261222reasoncodes
Revises: 20261221siteroles

Additive: the new column stays NULL on every existing row. error_msg now holds a code the screen
translates instead of the handler's English, and error_detail keeps that English for the tooltip
and the log.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261222reasoncodes"
down_revision = "20261221siteroles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("alert_log") as batch:
        batch.add_column(sa.Column("error_detail", sa.String(1000), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("alert_log") as batch:
        batch.drop_column("error_detail")
