"""The trail is a chain, and a verifier can say where it broke.

The point of the chain is that editing a row after the fact is visible: each row is sealed
with a key the database does not hold, and each seal covers the seal before it, so a changed
word or a deleted row shows up at a specific id rather than as a vague doubt.
"""

from __future__ import annotations

from sqlalchemy import select

from app.db.audit import verify_audit_chain
from app.db.models import AuditChainHead, AuditLog


async def _seed(db, count: int = 3) -> None:
    from app.db.audit import add_audit_event

    for index in range(count):
        await add_audit_event(
            db, "test.event", actor_user_id=None, target_type="test", target_id=index
        )
        await db.commit()


async def test_each_row_is_sealed_onto_the_one_before_it(db_session):
    await _seed(db_session, 3)

    rows = (await db_session.execute(select(AuditLog).order_by(AuditLog.id))).scalars().all()
    assert len(rows) == 3
    assert rows[0].prev_hash is None
    assert rows[1].prev_hash == rows[0].entry_hash
    assert rows[2].prev_hash == rows[1].entry_hash

    head = await db_session.get(AuditChainHead, 1)
    assert head is not None and head.last_hash == rows[-1].entry_hash
    assert head.last_id == rows[-1].id

    ok, bad_id, reason = await verify_audit_chain(db_session)
    assert ok, (bad_id, reason)


async def test_an_edited_row_is_caught_at_its_own_id(db_session):
    await _seed(db_session, 3)
    rows = (await db_session.execute(select(AuditLog).order_by(AuditLog.id))).scalars().all()
    victim = rows[1]
    victim.details = {"tampered": True}
    await db_session.commit()

    ok, bad_id, reason = await verify_audit_chain(db_session)
    assert not ok
    assert bad_id == victim.id
    assert "seal" in reason


async def test_a_deleted_row_breaks_the_link_at_the_next_one(db_session):
    await _seed(db_session, 3)
    rows = (await db_session.execute(select(AuditLog).order_by(AuditLog.id))).scalars().all()
    await db_session.delete(rows[1])
    await db_session.commit()

    ok, bad_id, reason = await verify_audit_chain(db_session)
    assert not ok
    assert bad_id == rows[2].id
    assert "prev_hash" in reason
