"""A held-back alert names the violation it belongs to.

Revision ID: 20261235suppviol
Revises: 20261234infcounters

alert_suppressions counts per camera, rule, reason and minute, so the console could only say
"this camera held twelve alerts back". It could not say which record they belong to, which is
the question a supervisor asks while looking at one violation: did this fire, and did we stay
quiet about it?

The column is nullable and nothing is backfilled. A suppression written before it existed
cannot be attributed without inventing a link, and a wrong link is worse than a null one: the
application fills it in at write time from the newest violation of the same camera and rule,
and picks up an unlinked row on the next repeat.

Additive and reversible.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261235suppviol"
down_revision = "20261234infcounters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # batch_alter_table so the same migration runs on SQLite, where a foreign key cannot be
    # added to an existing table in place.
    with op.batch_alter_table("alert_suppressions") as batch:
        batch.add_column(sa.Column("violation_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_alert_suppressions_violation_id",
            "violations",
            ["violation_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.create_index("ix_alert_suppressions_violation_id", ["violation_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("alert_suppressions") as batch:
        batch.drop_index("ix_alert_suppressions_violation_id")
        batch.drop_constraint("fk_alert_suppressions_violation_id", type_="foreignkey")
        batch.drop_column("violation_id")
