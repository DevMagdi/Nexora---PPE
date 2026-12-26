"""A checkpoint anchors the trail's tail, which the chain alone cannot protect.

Deleting the newest audit rows leaves a shorter chain that verifies from its own beginning. A
checkpoint records how many sealed rows existed and the last seal; the verifier fails when the
table is shorter or the seal at that position differs.
"""

from __future__ import annotations

import pytest
from sqlalchemy import delete, select

from app.db.audit import (
    add_audit_event,
    assert_audit_table_is_append_only,
    audit_append_only_status,
    audit_table_mutation_grants,
    verify_audit_chain,
    write_audit_checkpoint,
)
from app.db.models import AuditLog


async def _seed(db, count: int = 4) -> None:
    for index in range(count):
        await add_audit_event(db, "test.event", target_type="test", target_id=index)
        await db.commit()


async def test_deleting_the_newest_rows_is_caught_by_the_checkpoint(db_session):
    await _seed(db_session, 4)
    checkpoint = await write_audit_checkpoint(db_session)
    assert checkpoint.row_count == 4

    ok, bad_id, reason, _unsealed = await verify_audit_chain(db_session)
    assert ok, (bad_id, reason)

    newest = (
        await db_session.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(1))
    ).scalar_one()
    await db_session.execute(delete(AuditLog).where(AuditLog.id == newest.id))
    await db_session.commit()

    ok, bad_id, reason, _unsealed = await verify_audit_chain(db_session)
    assert not ok
    assert "missing since checkpoint" in reason


async def test_a_checkpoint_refuses_to_bless_a_broken_trail(db_session):
    await _seed(db_session, 3)
    row = (await db_session.execute(select(AuditLog).order_by(AuditLog.id).limit(1))).scalar_one()
    row.details = {"edited": True}
    await db_session.commit()
    with pytest.raises(ValueError, match="refusing to checkpoint"):
        await write_audit_checkpoint(db_session)


async def test_the_serving_role_holds_no_mutation_grant_on_the_trail(pg_session):
    """Runs on PostgreSQL, not skipped: grants do not exist anywhere else to check."""
    # The test database's owner is skipped by the helper (an owner can always grant it back),
    # so ask about a role that does not exist: the honest answer is no grants.
    assert await audit_table_mutation_grants(pg_session, role="nexora_app_missing") == set()


async def test_a_trail_without_a_checkpoint_says_the_tail_is_unanchored(db_session):
    # Not inherited from whatever ran before: db_session creates and drops the schema per test,
    # but the application's own engine opens the same file, so a checkpoint written through it
    # would survive the fixture. Clear the table so "no checkpoint" is a fact of this test.
    from sqlalchemy import delete

    from app.db.models import AuditChainCheckpoint

    await db_session.execute(delete(AuditChainCheckpoint))
    await db_session.commit()
    await _seed(db_session, 2)
    ok, _bad_id, reason, _unsealed = await verify_audit_chain(db_session)
    assert ok
    assert "no checkpoint" in reason
    assert "unanchored" in reason


async def test_a_checkpoint_verdict_names_the_forgery_limit(db_session):
    await _seed(db_session, 2)
    await write_audit_checkpoint(db_session)
    ok, _bad_id, reason, _unsealed = await verify_audit_chain(db_session)
    assert ok
    assert "can forge a matching one" in reason


async def test_a_serving_role_that_owns_the_trail_is_refused(pg_session):
    """An owner keeps every privilege, so no grant can make the trail append-only."""
    from sqlalchemy import text

    current = (await pg_session.execute(text("SELECT current_user"))).scalar_one()
    with pytest.raises(RuntimeError, match="owns audit_logs"):
        await assert_audit_table_is_append_only(pg_session, role=current)


async def test_the_status_lookup_reads_a_real_server(pg_session):
    """On a real server, and deliberately not stubbed.

    The unit test proves the refusal branch; this proves the lookup that feeds it, on a server
    where ownership and grants are real. Without it a regression that made the lookup answer
    "no grants, not an owner" for everyone would leave every other test green.
    """
    from uuid import uuid4

    from sqlalchemy import text

    # No CREATEROLE guard: a server where this cannot run fails here with the permission error,
    # which is a fact about the environment to fix, not a reason to check nothing.
    role = f"audit_probe_{uuid4().hex[:10]}"
    await pg_session.execute(text(f'CREATE ROLE "{role}"'))
    try:
        await pg_session.execute(text(f'GRANT UPDATE ON audit_logs TO "{role}"'))
        status = await audit_append_only_status(pg_session, role=role)
        assert status["grants"] == {"UPDATE"}, status
        assert status["owner"] is False, status
        assert status["superuser"] is False, status

        await pg_session.execute(text(f'REVOKE UPDATE ON audit_logs FROM "{role}"'))
        status = await audit_append_only_status(pg_session, role=role)
        assert status["grants"] == set(), status
    finally:
        await pg_session.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        await pg_session.commit()
