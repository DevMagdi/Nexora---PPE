"""The copies that cannot import the catalogue at runtime, checked against it.

Three places restate the roles because they run where roles.py does not: the pydantic Literal
that validates an account request, the console's own role union and capability fallback, and the
users table's CHECK constraint. A comment asking the next person to keep them in step does not fail a
build; these tests do.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, get_args

from app.core.roles import ADMIN, ROLES
from app.schemas.auth import UserCreateRequest, UserRole, UserUpdateRequest
from scripts.export_role_catalogue import TARGET, payload


def _literal_values(annotation: Any) -> set[str]:
    """The strings of a Literal, or of a Literal inside an Optional."""
    args = get_args(annotation)
    for arg in args:
        nested = get_args(arg)
        if nested:
            return set(nested)
    return set(args)


def test_the_request_literal_is_the_catalogue():
    assert set(get_args(UserRole)) == set(ROLES)


def test_the_assignable_literal_is_the_catalogue_without_the_administrator():
    assignable = set(ROLES) - {ADMIN}
    assert _literal_values(UserCreateRequest.model_fields["role"].annotation) == assignable
    assert _literal_values(UserUpdateRequest.model_fields["role"].annotation) == assignable


def test_the_export_the_console_is_checked_against_is_current():
    """A role added to roles.py fails here until the export is regenerated."""
    assert json.loads(TARGET.read_text(encoding="utf-8")) == payload()


def _model_role_literals() -> set[str]:
    """The roles the users table's CHECK constraint allows, read out of the model itself."""
    from app.db.models import User

    constraint = next(
        (c for c in User.__table_args__ if getattr(c, "name", None) == "ck_users_role_allowed"),
        None,
    )
    assert constraint is not None, "the users role CHECK constraint was renamed or removed"
    text = str(constraint.sqltext)
    inside = text[text.index("(") + 1 : text.rindex(")")]
    literals = set(re.findall(r"'([^']+)'", inside))
    assert literals, (
        "no role literals found in the users role CHECK text: the parser could not read it, so this "
        f"test proves nothing about the constraint it was handed ({text!r})"
    )
    return literals


def test_the_model_constraint_allows_exactly_the_catalogue():
    """The users table's CHECK constraint is a copy of the role list, so it drifts like one.

    It is the copy that matters most and is compared least: a role added here without a migration
    leaves existing installations rejecting the role, and a role added to roles.py without this
    constraint leaves new ones refusing to store it. Neither shows up in a green run, because nothing
    inserts the role. The migrations' own copies of this text are still uncompared.
    """
    allowed = _model_role_literals()
    assert allowed == set(ROLES), (
        f"the users role CHECK allows {sorted(allowed)} but the catalogue holds {sorted(ROLES)}: "
        f"missing {sorted(set(ROLES) - allowed)}, stale {sorted(allowed - set(ROLES))}"
    )


def test_the_migration_chain_lands_the_same_roles(tmp_path):
    """Run the chain and read the constraint back out, rather than comparing two files.

    The model constraint and the migrations' own copies of the same text can both be wrong in the same
    way, so comparing them proves nothing. This upgrades a throwaway SQLite database from nothing to
    head and reads what the chain actually built: a role added to the model without a migration, or a
    migration whose text is wrong, fails here - and it is the only check that sees what an installation
    created by the chain will reject.
    """
    database = tmp_path / "migrations.db"
    root = Path(__file__).resolve().parents[2]
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=root,
        # DATABASE_URL is the async URL the app runs on; alembic converts it to a sync
        # driver itself, so a bare sqlite:// here is not the shape the app accepts.
        env={
            **os.environ,
            "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
            "MIGRATION_DATABASE_URL": "",
        },
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]

    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
    assert row is not None, "the chain did not create the users table"
    match = re.search(r"CHECK\s*\(\s*role IN \(([^)]*)\)", row[0])
    assert match is not None, f"the migrated users table carries no role CHECK: {row[0]}"
    landed = set(re.findall(r"'([^']+)'", match.group(1)))
    assert landed == set(ROLES), (
        f"the migration chain allows {sorted(landed)} but the catalogue holds {sorted(ROLES)}: "
        f"missing {sorted(set(ROLES) - landed)}, stale {sorted(landed - set(ROLES))}"
    )


def test_a_service_account_is_not_offered_by_the_catalogue():
    """It cannot sign in, so the screen must not offer it as a role to hand out.

    `auth.py` refuses a service account at login by design: it is a machine identity. An account
    issued from the screen with that role is a login nobody can use, which is why it is out of
    the assignable set for the same reason a platform administrator is - both belong to the CLI.
    The role stays in the catalogue, with its name, because accounts holding it exist.
    """
    from app.api.routes.auth import role_catalogue
    from app.core.roles import SERVICE_ACCOUNT

    roles = {role.key: role for role in role_catalogue().roles}
    assert SERVICE_ACCOUNT in roles
    assert roles[SERVICE_ACCOUNT].label_ar
    assert roles[SERVICE_ACCOUNT].assignable is False
