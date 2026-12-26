"""The startup refusal, exercised rather than described.

The integration test can only make this point on PostgreSQL, where ownership exists, so on the
SQLite runs it skips and the refusal had no evidence behind it at all. These stub the status
lookup: they prove the branch that stops the process, and the words an operator reads.
"""

from __future__ import annotations

import pytest

from app.db import audit


def _status(**overrides):
    base = {"role": "nexora_app", "grants": set(), "owner": False, "superuser": False}
    base.update(overrides)
    return base


async def _with_status(monkeypatch, **overrides):
    async def status(db, role=None):
        return _status(**overrides)

    monkeypatch.setattr(audit, "audit_append_only_status", status)
    await audit.assert_audit_table_is_append_only(object())


async def test_a_serving_role_that_owns_the_trail_refuses_to_serve(monkeypatch):
    with pytest.raises(RuntimeError) as refused:
        await _with_status(monkeypatch, owner=True)
    message = str(refused.value)
    assert "nexora_app owns audit_logs" in message
    # The fix, named: an operator who reads this can act on it.
    assert "nexora_migrate" in message
    assert "upgrade_to_two_roles.sql" in message


async def test_a_superuser_serving_role_refuses_to_serve(monkeypatch):
    with pytest.raises(RuntimeError) as refused:
        await _with_status(monkeypatch, superuser=True)
    assert "is a superuser over audit_logs" in str(refused.value)


async def test_a_granted_update_on_the_trail_refuses_to_serve(monkeypatch):
    with pytest.raises(RuntimeError) as refused:
        await _with_status(monkeypatch, grants={"UPDATE"})
    message = str(refused.value)
    assert "can UPDATE audit_logs" in message
    assert "audit_insert_only.sql" in message


async def test_a_clean_serving_role_starts(monkeypatch):
    # The negative case has to be reachable, or every run above could be a test of the stub.
    await _with_status(monkeypatch)
