"""Eleven roles with a mandatory scope, approvals, retention and service tokens.

Revision ID: 20261228permissions
Revises: 20261227chain

The role catalogue widens from six job names to eleven, and every role now carries the kind of
scope it cannot exist without: a site, a site and a zone, a portfolio, or the whole
installation. Existing accounts are rewritten to their new names in the same transaction, so
nobody is locked out and no row is left holding a name the new table does not know.

Additive otherwise: two columns on users, and four new tables - service account tokens,
detection rules with their proposed/approved states, approval requests for the three actions
that need two people, and the retention settings whose default is three years with evidence
sealed for seven.
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "20261228permissions"
down_revision = "20261227chain"
branch_labels = None
depends_on = None

# The names the product used before the model was widened, and what they mean now.
LEGACY_ROLES = {
    "admin": "platform_admin",
    "supervisor": "site_supervisor",
    "hse": "hse_officer",
    "site_manager": "portfolio_owner",
    "contractor": "contractor_user",
    "viewer": "viewer",
}

ALLOWED_ROLES = (
    "platform_admin",
    "site_admin",
    "hse_manager",
    "hse_officer",
    "site_supervisor",
    "viewer",
    "auditor",
    "portfolio_owner",
    "contractor_admin",
    "contractor_user",
    "service_account",
    # Kept allowed so a half-migrated row, or a test that writes an old name, is refused by
    # the capability table rather than by a constraint error at insert time.
    "admin",
    "supervisor",
    "hse",
    "site_manager",
    "contractor",
)

logger = logging.getLogger("alembic.runtime.migration")

DEFAULT_RETENTION_DAYS = 1095  # three years
DEFAULT_LOCKED_DAYS = 2555  # seven years


def _has_role_constraint(bind) -> bool:
    """Whether the users table actually carries the role CHECK constraint.

    It does not on an installation that held a role value outside the old set when 20261217
    ran: that migration reported the value and skipped adding the constraint, on purpose. This
    migration used to drop it unconditionally, so those installations could not upgrade at all -
    the exact ones the earlier migration was written to protect.
    """
    inspector = sa.inspect(bind)
    return any(
        constraint.get("name") == "ck_users_role_allowed"
        for constraint in inspector.get_check_constraints("users")
    )


def upgrade() -> None:
    bind = op.get_bind()

    # The constraint has to allow the new names before any row is rewritten into one: the old
    # check would refuse the UPDATE, which is exactly what SQLite did the first time this ran.
    present = _has_role_constraint(bind)
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("zone", sa.String(80), nullable=True))
        batch.add_column(sa.Column("access_expires_at", sa.DateTime(), nullable=True))
        if present:
            batch.drop_constraint("ck_users_role_allowed", type_="check")

    # Now the old names can be rewritten.
    for old, new in LEGACY_ROLES.items():
        bind.execute(
            sa.text("UPDATE users SET role = :new WHERE role = :old"),
            {"new": new, "old": old},
        )

    # The constraint goes on last, and only when every row now holds a catalogue name. A row
    # with a value nobody recognises (an 'operator' written before the column was constrained)
    # is reported and left as it is: this migration rewrites what it knows and never blocks an
    # upgrade over a value it does not.
    unknown = sorted(
        str(row[0])
        for row in bind.execute(sa.text("SELECT DISTINCT role FROM users")).fetchall()
        if row[0] not in ALLOWED_ROLES
    )
    if unknown:
        logger.warning(
            "Users table holds role value(s) outside the catalogue: %s. The role column is left "
            "unconstrained; fix those accounts and re-run the upgrade. No row was changed.",
            unknown,
        )
    else:
        with op.batch_alter_table("users") as batch:
            batch.create_check_constraint(
                "ck_users_role_allowed",
                "role IN (" + ", ".join(f"'{role}'" for role in ALLOWED_ROLES) + ")",
            )

    op.create_table(
        "service_account_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("capabilities", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_service_account_tokens_user_id", "service_account_tokens", ["user_id"])
    op.create_index(
        "ix_service_account_tokens_token_hash", "service_account_tokens", ["token_hash"]
    )

    op.create_table(
        "detection_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "site_id",
            sa.Integer(),
            sa.ForeignKey("sites.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("zone", sa.String(80), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(16), nullable=False, server_default="proposed"),
        sa.Column("proposed_by", sa.Integer(), nullable=True),
        sa.Column("proposed_at", sa.DateTime(), nullable=False),
        sa.Column("approved_by", sa.Integer(), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("rejected_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('proposed', 'approved', 'rejected')", name="ck_detection_rules_status"
        ),
    )
    op.create_index("ix_detection_rules_site_id", "detection_rules", ["site_id"])

    op.create_table(
        "approval_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("target_type", sa.String(40), nullable=False),
        sa.Column("target_id", sa.String(64), nullable=True),
        sa.Column("site_id", sa.Integer(), nullable=True),
        sa.Column("payload", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("requested_by", sa.Integer(), nullable=False),
        sa.Column("requested_at", sa.DateTime(), nullable=False),
        sa.Column("decided_by", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired')",
            name="ck_approval_requests_status",
        ),
    )
    op.create_index("ix_approval_requests_action", "approval_requests", ["action"])
    op.create_index("ix_approval_requests_site_id", "approval_requests", ["site_id"])

    op.create_table(
        "retention_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "site_id",
            sa.Integer(),
            sa.ForeignKey("sites.id", ondelete="CASCADE"),
            nullable=True,
            unique=True,
        ),
        sa.Column("evidence_days", sa.Integer(), nullable=False, server_default="1095"),
        sa.Column("violations_days", sa.Integer(), nullable=False, server_default="1095"),
        sa.Column("evidence_locked_days", sa.Integer(), nullable=False, server_default="2555"),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
    )

    # The installation default: three years kept, evidence sealed for seven.
    op.execute(
        f"INSERT INTO retention_settings"
        f" (site_id, evidence_days, violations_days, evidence_locked_days, updated_at)"
        f" VALUES (NULL, {DEFAULT_RETENTION_DAYS}, {DEFAULT_RETENTION_DAYS},"
        f" {DEFAULT_LOCKED_DAYS}, CURRENT_TIMESTAMP)"
    )


def downgrade() -> None:
    op.drop_table("retention_settings")
    op.drop_index("ix_approval_requests_site_id", table_name="approval_requests")
    op.drop_index("ix_approval_requests_action", table_name="approval_requests")
    op.drop_table("approval_requests")
    op.drop_index("ix_detection_rules_site_id", table_name="detection_rules")
    op.drop_table("detection_rules")
    op.drop_index("ix_service_account_tokens_token_hash", table_name="service_account_tokens")
    op.drop_index("ix_service_account_tokens_user_id", table_name="service_account_tokens")
    op.drop_table("service_account_tokens")
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_role_allowed", type_="check")
        batch.create_check_constraint(
            "ck_users_role_allowed",
            "role IN ('admin', 'supervisor', 'hse', 'site_manager', 'contractor', 'viewer')",
        )
        batch.drop_column("access_expires_at")
        batch.drop_column("zone")
