"""Restricted zones: a polygon any person inside it is an alert, with optional hours.

Revision ID: 20261224restricted
Revises: 20261218alertsupp

Additive only, and nothing existing changes behaviour:

- the new zone kind is a value in a column that was already free text, so a camera with work
  and ignore zones keeps exactly the polygons it had;
- every existing zone comes up ``window_mode = "always"``, which is the shape a work or
  ignore zone has by definition;
- a restricted zone is evaluated outside the PPE gate (app/core/restricted.py), so a camera
  that is silent today for want of a work zone stays silent for PPE and starts alerting on
  entry only where somebody drew a restricted polygon.

The zone kind was constrained to work and ignore in 20261218zones, and that constraint is
what made a restricted insert fail on PostgreSQL while every SQLite test passed: SQLite ran
the tests from the models, which carried no such constraint. The third kind is added to the
constraint here, and the model now carries the same constraint so the two cannot drift again.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261224restricted"
down_revision = "20261218alertsupp"
branch_labels = None
depends_on = None


KINDS_BEFORE = "kind IN ('work', 'ignore')"
KINDS_AFTER = "kind IN ('work', 'ignore', 'restricted')"


def upgrade() -> None:
    with op.batch_alter_table("camera_zones") as batch:
        batch.drop_constraint("ck_camera_zones_kind", type_="check")
        batch.create_check_constraint("ck_camera_zones_kind", KINDS_AFTER)
        batch.add_column(
            sa.Column(
                "window_mode",
                sa.String(10),
                nullable=False,
                server_default="always",
            )
        )
        batch.add_column(sa.Column("window_days", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("window_start", sa.String(5), nullable=True))
        batch.add_column(sa.Column("window_end", sa.String(5), nullable=True))


def downgrade() -> None:
    # The old constraint cannot hold a restricted row, so those rows go with it. A downgrade
    # that silently kept them would fail on the constraint instead of saying what it did.
    op.execute("DELETE FROM camera_zones WHERE kind = 'restricted'")
    with op.batch_alter_table("camera_zones") as batch:
        batch.drop_constraint("ck_camera_zones_kind", type_="check")
        batch.create_check_constraint("ck_camera_zones_kind", KINDS_BEFORE)
        batch.drop_column("window_end")
        batch.drop_column("window_start")
        batch.drop_column("window_days")
        batch.drop_column("window_mode")
