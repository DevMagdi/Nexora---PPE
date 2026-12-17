"""Site roles: HSE, plant manager and contractor.

Revision ID: 20261221siteroles
Revises: 20261220zonegate

Widens the allowed role set on users. Nothing is renamed and nothing is removed: every existing
account keeps its role, and the constraint only stops rejecting the three roles an Egyptian site
actually needs. A contractor account is expected to carry a site_id; that rule is enforced in the
API, because it is a rule about a request, not about a column.
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

logger = logging.getLogger("alembic.runtime.migration")

revision = "20261221siteroles"
down_revision = "20261220zonegate"
branch_labels = None
depends_on = None

_ALLOWED = "'admin', 'supervisor', 'hse', 'site_manager', 'contractor', 'viewer'"
_PREVIOUS = "'admin', 'supervisor', 'viewer'"


_ALLOWED_ROLES = {"admin", "supervisor", "hse", "site_manager", "contractor", "viewer"}


def _unknown_roles() -> list[str]:
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT DISTINCT role FROM users")).fetchall()
    return [row[0] for row in rows if row[0] not in _ALLOWED_ROLES]


def upgrade() -> None:
    # Same contract as 20261217role: an account holding a value nobody recognises is reported
    # and left alone. Widening the set must never rewrite somebody's row or block an upgrade.
    unknown = _unknown_roles()
    if unknown:
        logger.warning(
            "Users table holds role value(s) outside %s: %s. The role column is left as it "
            "is; fix those accounts and re-run the upgrade. No row was changed.",
            sorted(_ALLOWED_ROLES),
            sorted(str(value) for value in unknown),
        )
        return
    if op.get_bind().dialect.name == "sqlite":
        # SQLite has no ALTER for a CHECK constraint and does not reflect one by name, so the
        # table is rebuilt: the old constraint leaves with the old table and the widened one is
        # created on the copy.
        with op.batch_alter_table("users", recreate="always") as batch:
            batch.create_check_constraint("ck_users_role_allowed", f"role IN ({_ALLOWED})")
        return
    op.drop_constraint("ck_users_role_allowed", "users", type_="check")
    op.create_check_constraint("ck_users_role_allowed", "users", f"role IN ({_ALLOWED})")


def downgrade() -> None:
    # Downgrade is only safe once no account carries a role the old constraint rejects.
    op.execute(
        "UPDATE users SET role = 'viewer' "
        "WHERE role IN ('hse', 'site_manager', 'contractor')"
    )
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("users", recreate="always") as batch:
            batch.create_check_constraint("ck_users_role_allowed", f"role IN ({_PREVIOUS})")
        return
    op.drop_constraint("ck_users_role_allowed", "users", type_="check")
    op.create_check_constraint("ck_users_role_allowed", "users", f"role IN ({_PREVIOUS})")
