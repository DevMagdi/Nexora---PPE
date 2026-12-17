"""Per-camera zone gate mode.

Revision ID: 20261220zonegate
Revises: 20261219dvr

Additive only, and the default is the behaviour that already existed: every camera comes up
"anchored", so no site's violations change until somebody chooses a different gate. The
column exists so a camera that cannot resolve a distant person can say so instead of going
quiet, without changing what counts as a violation anywhere else.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261220zonegate"
down_revision = "20261219dvr"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("cameras") as batch:
        batch.add_column(
            sa.Column(
                "zone_gate_mode",
                sa.String(16),
                nullable=False,
                server_default="anchored",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("cameras") as batch:
        batch.drop_column("zone_gate_mode")
