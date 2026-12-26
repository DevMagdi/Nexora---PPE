"""A site name is a plant's own name, and 100 characters is not enough of it.

Revision ID: 20261237sitename
Revises: 20261236mergeheads

A site names itself with its trade name, its branch and its governorate - the demo's own first
site, «مصنع الرواد للبلاستيك والنايلون — العاشر من رمضان (بيانات تجريبية)», is 66 characters
before anybody adds a legal suffix, and a real customer's is longer. The column, the request
schema and the form were all capped at 100, so the product refused a name it could otherwise
store, and a seed or an import that did not go through the schema failed outright on
PostgreSQL while SQLite ignored the limit and hid it.

Widening a varchar is a metadata change on PostgreSQL - no table rewrite, no lock held for the
length of a copy - and a table copy on SQLite through batch_alter_table. Additive and
reversible; no data is rewritten and no row is touched.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261237sitename"
down_revision = "20261236mergeheads"
branch_labels = None
depends_on = None

OLD = sa.String(length=100)
NEW = sa.String(length=200)


def upgrade() -> None:
    with op.batch_alter_table("sites") as batch:
        batch.alter_column("name", existing_type=OLD, type_=NEW, existing_nullable=False)


def downgrade() -> None:
    # Refused rather than silently truncating: a name that no longer fits cannot be cut down
    # without changing which plant the record is about. Asked in SQL, so it behaves the same
    # on PostgreSQL and on SQLite.
    bind = op.get_bind()
    too_long = bind.execute(
        sa.text("SELECT count(*) FROM sites WHERE length(name) > 100")
    ).scalar_one()
    if too_long:
        raise RuntimeError(
            f"{too_long} site name(s) are longer than 100 characters; widening this column "
            "cannot be undone without cutting them, which would change which plant the record "
            "is about"
        )
    with op.batch_alter_table("sites") as batch:
        batch.alter_column("name", existing_type=NEW, type_=OLD, existing_nullable=False)
