"""A portfolio owner reads the sites in its portfolio, and only those.

Revision ID: 20261229portfolio
Revises: 20261228permissions

Additive: both columns are nullable and nothing is backfilled. A site with no portfolio belongs
to no portfolio, and an owner with no portfolio is refused by the API rather than treated as
installation-wide - the same rule the site-scoped roles already follow.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261229portfolio"
down_revision = "20261228permissions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("sites") as batch:
        batch.add_column(sa.Column("portfolio", sa.String(80), nullable=True))
        batch.create_index("ix_sites_portfolio", ["portfolio"])
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("portfolio", sa.String(80), nullable=True))
        batch.create_index("ix_users_portfolio", ["portfolio"])


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_index("ix_users_portfolio")
        batch.drop_column("portfolio")
    with op.batch_alter_table("sites") as batch:
        batch.drop_index("ix_sites_portfolio")
        batch.drop_column("portfolio")
