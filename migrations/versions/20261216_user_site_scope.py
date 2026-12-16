"""Scope a console account to one industrial site.

Revision ID: 20261216scope
Revises: 20261024src

Forward upgrade is additive: every existing account keeps ``site_id = NULL``, which
means "every site" — exactly the behaviour it has today. Only an administrator who
assigns a site narrows an account.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261216scope"
down_revision = "20261024src"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("site_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_users_site_id_sites", "sites", ["site_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_index("ix_users_site_id", ["site_id"])


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_index("ix_users_site_id")
        batch.drop_constraint("fk_users_site_id_sites", type_="foreignkey")
        batch.drop_column("site_id")
