"""The audit trail becomes a chain, and a head row every writer locks.

Revision ID: 20261227chain
Revises: 20261226sessions

Additive. Rows written before this migration carry no seal: the chain starts here, and the
verifier says so rather than pretending the older rows were sealed. Sealing them would mean
recomputing their hashes with the application's key inside the database, which is exactly the
kind of convenience that makes a chain worthless.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261227chain"
down_revision = "20261226sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("audit_logs") as batch:
        batch.add_column(sa.Column("prev_hash", sa.String(64), nullable=True))
        batch.add_column(sa.Column("entry_hash", sa.String(64), nullable=True))
        batch.create_index("ix_audit_logs_entry_hash", ["entry_hash"])

    op.create_table(
        "audit_chain_head",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("last_hash", sa.String(64), nullable=True),
        sa.Column("last_id", sa.Integer(), nullable=True),
    )
    op.execute("INSERT INTO audit_chain_head (id, last_hash, last_id) VALUES (1, NULL, NULL)")


def downgrade() -> None:
    op.drop_table("audit_chain_head")
    with op.batch_alter_table("audit_logs") as batch:
        batch.drop_index("ix_audit_logs_entry_hash")
        batch.drop_column("entry_hash")
        batch.drop_column("prev_hash")
