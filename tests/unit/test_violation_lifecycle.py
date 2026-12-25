"""The vocabulary of a closure: severity, due time, ownership, state.

These are the decisions the rest of the lifecycle is built on, so they are tested on their own
rather than only through a route. The last test compares the frozen copy inside the migration
with the module today: a severity table that changes in one place and not the other gives two
different due times for the same incident, depending on whether the row predates the upgrade.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.core.roles import (
    AUDITOR,
    CONTRACTOR_USER,
    HSE_MANAGER,
    HSE_OFFICER,
    PLATFORM_ADMIN,
    PORTFOLIO_OWNER,
    SITE_ADMIN,
    SITE_SUPERVISOR,
    VIEWER,
)
from app.core.violation_lifecycle import (
    ACKNOWLEDGED,
    CLOSED,
    DEFAULT_SEVERITY,
    DUE_MINUTES,
    OPEN,
    SEVERITY_CRITICAL,
    SEVERITY_HIGH,
    SEVERITY_MEDIUM,
    SITE_CHAIN,
    STARTING_ROLE,
    due_at_for,
    due_minutes_for,
    is_overdue,
    may_close,
    minutes_overdue,
    next_role_up,
    severity_for,
    status_of,
)

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "migrations"
    / "versions"
    / "20261232_violation_lifecycle.py"
)


def test_the_rule_decides_the_severity():
    assert severity_for("NO-Hardhat") == SEVERITY_CRITICAL
    assert severity_for("NO-Safety Vest") == SEVERITY_HIGH
    assert severity_for("NO-Boot") == SEVERITY_HIGH
    assert severity_for("NO-Gloves") == SEVERITY_MEDIUM
    assert severity_for("NO-Goggles") == SEVERITY_MEDIUM
    assert severity_for("restricted_zone_unauthorized") == SEVERITY_CRITICAL


def test_one_rule_has_one_spelling():
    """The same rule written three ways is the same rule, not three severities."""
    for spelling in ("NO-Hardhat", "no_hardhat", "no hardhat", " NO-HARDHAT "):
        assert severity_for(spelling) == SEVERITY_CRITICAL


def test_an_unknown_rule_is_not_guessed_low():
    """A type this table has never met gets the default, not the lightest treatment."""
    assert severity_for("SOMETHING-NEW") == DEFAULT_SEVERITY
    assert severity_for(None) == DEFAULT_SEVERITY
    assert DEFAULT_SEVERITY != SEVERITY_MEDIUM


def test_the_due_time_counts_from_the_incident_not_from_now():
    happened = datetime(2026, 12, 25, 6, 0)
    assert due_at_for(SEVERITY_CRITICAL, happened) == happened + timedelta(minutes=30)
    assert due_at_for(SEVERITY_HIGH, happened) == happened + timedelta(minutes=120)
    assert due_at_for(SEVERITY_MEDIUM, happened) == happened + timedelta(minutes=480)
    # An unknown severity is treated as the default one rather than as never due.
    assert due_minutes_for("nonsense") == DUE_MINUTES[DEFAULT_SEVERITY]


def test_overdue_is_a_comparison_and_a_closed_row_is_never_overdue():
    due = datetime(2026, 12, 25, 6, 30)
    assert is_overdue(due, None, datetime(2026, 12, 25, 6, 31)) is True
    assert is_overdue(due, None, datetime(2026, 12, 25, 6, 29)) is False
    assert is_overdue(due, datetime(2026, 12, 25, 6, 20), datetime(2026, 12, 25, 9, 0)) is False
    # A row with no due time at all is not silently "overdue" or silently "fine".
    assert is_overdue(None, None, datetime(2026, 12, 25, 9, 0)) is False
    assert minutes_overdue(due, datetime(2026, 12, 25, 7, 10)) == 40
    assert minutes_overdue(due, datetime(2026, 12, 25, 6, 0)) == 0


def test_the_state_is_derived_and_closed_wins():
    now = datetime.now(UTC).replace(tzinfo=None)
    assert status_of(None, None) == OPEN
    assert status_of(now, None) == ACKNOWLEDGED
    assert status_of(now, now) == CLOSED
    # Closing without acknowledging is one step, and the row still reads as closed.
    assert status_of(None, now) == CLOSED


def test_the_chain_climbs_one_step_and_stops_inside_the_site():
    assert next_role_up(SITE_SUPERVISOR) == HSE_OFFICER
    assert next_role_up(HSE_OFFICER) == HSE_MANAGER
    assert next_role_up(HSE_MANAGER) == SITE_ADMIN
    # The top of the site's chain is a real answer: a plant's shift does not escalate to the
    # platform operator, who answers for the installation.
    assert next_role_up(SITE_ADMIN) is None
    # A row written before the chain existed starts at the bottom rather than nowhere.
    assert next_role_up("") == STARTING_ROLE
    assert next_role_up("viewer") == STARTING_ROLE
    assert SITE_CHAIN[0] == STARTING_ROLE


def test_ownership_decides_who_may_close():
    assert may_close(SITE_SUPERVISOR, SITE_SUPERVISOR) is True
    assert may_close(HSE_MANAGER, SITE_SUPERVISOR) is True
    assert may_close(SITE_ADMIN, SITE_SUPERVISOR) is True
    # Once it moved up, the role it left can no longer close it.
    assert may_close(SITE_SUPERVISOR, HSE_MANAGER) is False
    assert may_close(HSE_OFFICER, HSE_MANAGER) is False
    # Roles that never own a violation cannot close one by being senior elsewhere.
    assert may_close(PLATFORM_ADMIN, SITE_ADMIN) is True
    assert may_close(PORTFOLIO_OWNER, SITE_SUPERVISOR) is True
    assert may_close(VIEWER, SITE_SUPERVISOR) is False
    assert may_close(AUDITOR, SITE_SUPERVISOR) is True
    assert may_close(CONTRACTOR_USER, SITE_SUPERVISOR) is False
    # A blank owner role is read as the bottom of the chain, not as "anybody".
    assert may_close(VIEWER, "") is False


def _migration_module():
    spec = importlib.util.spec_from_file_location("migration_20261232violifecycle", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_frozen_copy_in_the_migration_still_agrees():
    """The migration carries its own severity table on purpose; this is what keeps them equal."""
    migration = _migration_module()
    assert migration.DUE_MINUTES == DUE_MINUTES
    assert migration.DEFAULT_SEVERITY == DEFAULT_SEVERITY
    assert migration.STARTING_ROLE == STARTING_ROLE
    for rule, severity in migration.SEVERITY_BY_RULE.items():
        assert severity_for(rule) == severity, rule


@pytest.mark.parametrize("rule", ["NO-Hardhat", "NO-Safety Vest", "NO-Boot", "NO-Gloves"])
def test_every_rule_a_checkpoint_can_raise_has_a_severity(rule):
    """A rule the detector can raise must not fall through to the default by accident."""
    migration = _migration_module()
    assert migration._rule_key(rule) in migration.SEVERITY_BY_RULE
