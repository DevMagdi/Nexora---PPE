"""The shared model's counters are written down, not only counted.

Revision ID: 20261234infcounters
Revises: 20261233violqueue

``completed`` and ``dropped`` lived in the inference worker's memory, so a killed process
took them with it: the frames an outage cost were invisible afterwards, and the next process
started both at zero as if nothing had been lost. This is the one row that carries them
across a restart, with the moment counting began so a total has a period attached to it.

Additive and reversible. An empty table is created; the application writes the first row.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261234infcounters"
down_revision = "20261233violqueue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inference_counters",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("completed", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("dropped", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("counted_since", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("inference_counters")
