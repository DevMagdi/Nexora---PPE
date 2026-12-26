"""The audit trail is append-only on a fresh install, and anchored by a checkpoint.

Revision ID: 20261236auditgrant
Revises: 20261235reopen

scripts/db_roles.sql revoked UPDATE and DELETE before any table existed, so the statement failed
and the default privilege granted both on the table the migrations created afterwards. This
migration runs after audit_logs exists and removes them for the serving role, and creates the
checkpoint table with INSERT and SELECT only.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261236auditgrant"
down_revision = "20261235reopen"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "audit_chain_checkpoints" not in sa.inspect(bind).get_table_names():
        op.create_table(
            "audit_chain_checkpoints",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("row_count", sa.Integer(), nullable=False),
            sa.Column("last_hash", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
    if bind.dialect.name != "postgresql":
        return
    role = bind.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app'")).scalar()
    if role:
        bind.execute(sa.text("REVOKE UPDATE, DELETE ON audit_logs FROM nexora_app"))
        # A fresh install has no default-privilege grant yet if db_roles.sql ran before the
        # tables existed; the append-only half is useless if the role cannot append.
        bind.execute(sa.text("GRANT SELECT, INSERT ON audit_logs TO nexora_app"))
        bind.execute(sa.text("REVOKE UPDATE, DELETE ON audit_chain_checkpoints FROM nexora_app"))
        bind.execute(sa.text("GRANT SELECT, INSERT ON audit_chain_checkpoints TO nexora_app"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        role = bind.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app'")).scalar()
        if role:
            bind.execute(sa.text("GRANT UPDATE, DELETE ON audit_logs TO nexora_app"))
    op.drop_table("audit_chain_checkpoints")
