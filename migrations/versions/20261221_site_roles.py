"""Site roles: HSE, plant manager and contractor.

Revision ID: 20261221siteroles
Revises: 20261220zonegate

Widens the allowed role set on users. Nothing is renamed and nothing is removed: every existing
account keeps its role, and the constraint only stops rejecting the three roles an Egyptian site
actually needs. A contractor account is expected to carry a site_id; that rule is enforced in the
API, because it is a rule about a request, not about a column.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261221siteroles"
down_revision = "20261220zonegate"
branch_labels = None
depends_on = None

_ALLOWED = "'admin', 'supervisor', 'hse', 'site_manager', 'contractor', 'viewer'"
_PREVIOUS = "'admin', 'supervisor', 'viewer'"


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_role_allowed", type_="check")
        batch.create_check_constraint("ck_users_role_allowed", f"role IN ({_ALLOWED})")


def downgrade() -> None:
    # Downgrade is only safe once no account carries a role the old constraint rejects.
    op.execute(
        "UPDATE users SET role = 'viewer' "
        "WHERE role IN ('hse', 'site_manager', 'contractor')"
    )
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_role_allowed", type_="check")
        batch.create_check_constraint("ck_users_role_allowed", f"role IN ({_PREVIOUS})")
