"""A violation is owned, due, and closed by a named person who says what they did.

Revision ID: 20261232violifecycle
Revises: 20261232headstate

Additive and nullable throughout except for two columns that carry a server default, so an
installation upgrading in place keeps every row it had. The backfill below gives each existing
violation the severity and due time its rule implies, counted from the moment the incident
happened rather than from the upgrade: a violation from last Tuesday is not given a fresh two
hours because the site upgraded today.

The severity table is copied into this migration on purpose. A migration is a frozen step in a
database's history; importing today's ``app/core/violation_lifecycle.py`` would mean a future
edit to that table silently changing what this migration did on a machine that runs it next
year. The copies that must agree are compared by ``tests/unit/test_violation_lifecycle.py``.
"""

from __future__ import annotations

from datetime import timedelta

import sqlalchemy as sa
from alembic import op

revision = "20261232violifecycle"
down_revision = "20261232headstate"
branch_labels = None
depends_on = None

# Frozen copy of the rule-to-severity judgement at the time of this migration.
SEVERITY_BY_RULE = {
    "no hardhat": "critical",
    "no safety vest": "high",
    "no boot": "high",
    "no safety boots": "high",
    "no gloves": "medium",
    "no goggles": "medium",
    "restricted zone": "critical",
    "restricted zone unauthorized": "critical",
    "restricted zone undetermined": "high",
    "restricted zone authorized": "medium",
}
DUE_MINUTES = {"critical": 30, "high": 120, "medium": 480}
DEFAULT_SEVERITY = "high"
STARTING_ROLE = "site_supervisor"

violations = sa.table(
    "violations",
    sa.column("id", sa.Integer),
    sa.column("violation_type", sa.String),
    sa.column("timestamp", sa.DateTime),
    sa.column("severity", sa.String),
    sa.column("due_at", sa.DateTime),
    sa.column("responsible_role", sa.String),
)


def _rule_key(name: str | None) -> str:
    text = str(name or "").strip()
    for separator in ("_", "-"):
        text = text.replace(separator, " ")
    return " ".join(text.split()).casefold()


def _severity(violation_type: str | None) -> str:
    return SEVERITY_BY_RULE.get(_rule_key(violation_type), DEFAULT_SEVERITY)


def upgrade() -> None:
    with op.batch_alter_table("violations") as batch:
        batch.add_column(
            sa.Column("severity", sa.String(16), nullable=False, server_default=DEFAULT_SEVERITY)
        )
        batch.add_column(sa.Column("due_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("acknowledged_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("acknowledged_by", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("owner_user_id", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column(
                "responsible_role", sa.String(20), nullable=False, server_default=STARTING_ROLE
            )
        )
        batch.add_column(sa.Column("escalated_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("escalated_to_role", sa.String(20), nullable=True))
        batch.add_column(sa.Column("closed_by", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("action_taken", sa.Text(), nullable=True))
        batch.add_column(sa.Column("closure_evidence", sa.Text(), nullable=True))
        batch.create_check_constraint(
            "ck_violations_severity", "severity IN ('critical', 'high', 'medium')"
        )
    op.create_index("ix_violations_due_at", "violations", ["due_at"])
    op.create_index("ix_violations_owner_user_id", "violations", ["owner_user_id"])

    # The backfill, in id order and in batches, so a plant with a year of history does not
    # hold one transaction open for the whole table.
    bind = op.get_bind()
    last_id = 0
    while True:
        rows = bind.execute(
            sa.select(violations.c.id, violations.c.violation_type, violations.c.timestamp)
            .where(violations.c.id > last_id, violations.c.due_at.is_(None))
            .order_by(violations.c.id)
            .limit(500)
        ).fetchall()
        if not rows:
            break
        for row in rows:
            severity = _severity(row.violation_type)
            started = row.timestamp
            due = None
            if started is not None:
                minutes = DUE_MINUTES.get(severity, DUE_MINUTES[DEFAULT_SEVERITY])
                due = started + timedelta(minutes=minutes)
            bind.execute(
                sa.update(violations)
                .where(violations.c.id == row.id)
                .values(severity=severity, due_at=due, responsible_role=STARTING_ROLE)
            )
            last_id = row.id


def downgrade() -> None:
    op.drop_index("ix_violations_owner_user_id", table_name="violations")
    op.drop_index("ix_violations_due_at", table_name="violations")
    with op.batch_alter_table("violations") as batch:
        batch.drop_constraint("ck_violations_severity", type_="check")
        batch.drop_column("closure_evidence")
        batch.drop_column("action_taken")
        batch.drop_column("closed_by")
        batch.drop_column("escalated_to_role")
        batch.drop_column("escalated_at")
        batch.drop_column("responsible_role")
        batch.drop_column("owner_user_id")
        batch.drop_column("acknowledged_by")
        batch.drop_column("acknowledged_at")
        batch.drop_column("due_at")
        batch.drop_column("severity")
