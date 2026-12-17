"""The copies that cannot import the catalogue at runtime, checked against it.

Two places restate the roles because they run where roles.py does not: the pydantic Literal
that validates an account request, and the console's own role union and capability fallback.
A comment asking the next person to keep them in step does not fail a build; these tests do.
"""

from __future__ import annotations

import json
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
