"""The copies that cannot import the catalogue at runtime, checked against it.

Three places restate the roles because they run where roles.py does not: the pydantic Literal
that validates an account request, the console's own role union and capability fallback, and the
users table's CHECK constraint. A comment asking the next person to keep them in step does not fail a
build; these tests do.
"""

from __future__ import annotations

import json
import re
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
    return set(re.findall(r"'([^']+)'", inside))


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
