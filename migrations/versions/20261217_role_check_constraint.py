"""Constrain the account role to the three roles the console actually has.

Revision ID: 20261217role
Revises: 20261217camcred

The column was free text, so one wrong value in the database produced an account with no
permissions, or one nobody expected. The API already validates the role on write; this
closes the last door, the database itself.

Conservative by design: if the database already holds a value outside the set, the
migration reports the offending values and leaves the column unconstrained rather than
rewriting somebody's account or blocking the upgrade.
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "20261217role"
down_revision = "20261217camcred"
branch_labels = None
depends_on = None

ALLOWED_ROLES = ("admin", "supervisor", "viewer")
CONSTRAINT = "ck_users_role_allowed"
logger = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    bind = op.get_bind()
    unknown = [
        row[0]
        for row in bind.execute(sa.text("SELECT DISTINCT role FROM users")).fetchall()
        if row[0] not in ALLOWED_ROLES
    ]
    if unknown:
        logger.warning(
            "Users table holds role value(s) outside %s: %s. The role column is left "
            "unconstrained; fix those accounts and re-run the upgrade to add the "
            "constraint. No row was changed.",
            list(ALLOWED_ROLES),
            sorted(str(value) for value in unknown),
        )
        return
    with op.batch_alter_table("users") as batch:
        batch.create_check_constraint(
            CONSTRAINT, "role IN (" + ", ".join(repr(role) for role in ALLOWED_ROLES) + ")"
        )


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint(CONSTRAINT, type_="check")
