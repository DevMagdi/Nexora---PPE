"""A restricted zone can name the vest colour its authorised people wear.

Revision ID: 20261225vest
Revises: 20261224restricted

Additive: every existing zone keeps vest_colour NULL, which means the authorisation layer is
off for it and an entry is reported exactly as it was before this migration. A zone that
names a colour gets the three-verdict behaviour (authorised, unauthorised, undetermined).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261225vest"
down_revision = "20261224restricted"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("camera_zones") as batch:
        batch.add_column(sa.Column("vest_colour", sa.String(16), nullable=True))
        batch.add_column(sa.Column("vest_tolerance_degrees", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("camera_zones") as batch:
        batch.drop_column("vest_tolerance_degrees")
        batch.drop_column("vest_colour")
