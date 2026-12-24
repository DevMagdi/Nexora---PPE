"""A second factor for the accounts that can change the installation, and a session per device.

Revision ID: 20261226sessions
Revises: 20261225vest

Additive. Existing accounts keep working: the two-factor requirement is enforced at login for
the roles in roles.TWO_FACTOR_ROLES, and an account with no confirmed seed is walked through
enrolment on its next login. Existing tokens have no session id and are not bound to a row,
so nobody is signed out by the upgrade.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261226sessions"
down_revision = "20261225vest"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("totp_secret_enc", sa.Text(), nullable=True))
        batch.add_column(sa.Column("totp_confirmed_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("totp_last_counter", sa.Integer(), nullable=True))

    op.create_table(
        "user_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=False, server_default="access"),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("ip_hash", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.String(200), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_reason", sa.String(40), nullable=True),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_user_sessions_user_id", table_name="user_sessions")
    op.drop_table("user_sessions")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("totp_last_counter")
        batch.drop_column("totp_confirmed_at")
        batch.drop_column("totp_secret_enc")
