"""The users table allows exactly the roles the catalogue publishes.

Revision ID: 20261231rolecatalogue
Revises: 20261230retapproval

The constraint still allowed the five legacy names because the 20261228 migration had not yet
rewritten every row when it was written. That migration has run, so they are removed here.

The upgrade proves the data first: if any row still holds a name outside the catalogue, it
reports the offending values and leaves the constraint exactly as it was rather than rewriting
an account or blocking an upgrade. roles.py keeps resolving the legacy names, which is a
migration aid for a restored dump, not an input this database accepts.
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "20261231rolecatalogue"
down_revision = "20261230retapproval"
branch_labels = None
depends_on = None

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
)
LEGACY_ROLES = ("admin", "supervisor", "hse", "site_manager", "contractor")
CONSTRAINT = "ck_users_role_allowed"
logger = logging.getLogger("alembic.runtime.migration")


def _existing_check_constraints(bind) -> set[str]:
    """The CHECK constraints the users table actually has.

    A database that held an unknown role when the earlier constraint migration ran has no
    constraint at all: that migration reported the value and skipped. Dropping a constraint that
    is not there raises, so the name is looked up first.
    """
    inspector = sa.inspect(bind)
    return {
        constraint["name"]
        for constraint in inspector.get_check_constraints("users")
        if constraint.get("name")
    }


def upgrade() -> None:
    bind = op.get_bind()
    unknown = sorted(
        str(row[0])
        for row in bind.execute(sa.text("SELECT DISTINCT role FROM users")).fetchall()
        if row[0] not in ALLOWED_ROLES
    )
    if unknown:
        logger.warning(
            "Users table still holds role value(s) outside the catalogue: %s. The constraint is "
            "left as it is; fix those accounts and re-run the upgrade. No row was changed.",
            unknown,
        )
        return
    present = _existing_check_constraints(bind)
    with op.batch_alter_table("users") as batch:
        if CONSTRAINT in present:
            batch.drop_constraint(CONSTRAINT, type_="check")
        batch.create_check_constraint(
            CONSTRAINT, "role IN (" + ", ".join(repr(role) for role in ALLOWED_ROLES) + ")"
        )


def downgrade() -> None:
    present = _existing_check_constraints(op.get_bind())
    with op.batch_alter_table("users") as batch:
        if CONSTRAINT in present:
            batch.drop_constraint(CONSTRAINT, type_="check")
        batch.create_check_constraint(
            CONSTRAINT,
            "role IN (" + ", ".join(repr(role) for role in ALLOWED_ROLES + LEGACY_ROLES) + ")",
        )
