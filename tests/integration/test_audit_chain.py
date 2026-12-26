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

    ok, bad_id, reason, _unsealed = await verify_audit_chain(db_session)
    assert ok, (bad_id, reason)


async def test_an_edited_row_is_caught_at_its_own_id(db_session):
    await _seed(db_session, 3)
    rows = (await db_session.execute(select(AuditLog).order_by(AuditLog.id))).scalars().all()
    victim = rows[1]
    victim.details = {"tampered": True}
    await db_session.commit()

    ok, bad_id, reason, _unsealed = await verify_audit_chain(db_session)
    assert not ok
    assert bad_id == victim.id
    assert "seal" in reason


async def test_a_deleted_row_breaks_the_link_at_the_next_one(db_session):
    await _seed(db_session, 3)
    rows = (await db_session.execute(select(AuditLog).order_by(AuditLog.id))).scalars().all()
    await db_session.delete(rows[1])
    await db_session.commit()

    ok, bad_id, reason, _unsealed = await verify_audit_chain(db_session)
    assert not ok
    assert bad_id == rows[2].id
    assert "prev_hash" in reason


async def test_an_unsealed_prefix_is_legacy_and_does_not_break_the_chain(db_session):
    """Rows before the first seal are what predates the chain, and are counted."""
    db_session.add(AuditLog(action="imported.unsealed", target_type="test", details={}))
    await db_session.commit()
    await _seed(db_session, 2)

    ok, bad_id, reason, unsealed = await verify_audit_chain(db_session)
    assert ok, (bad_id, reason)
    assert unsealed == 1


async def test_a_nulled_seal_after_a_sealed_row_is_a_break(db_session):
    """Nulling the newest row's seal is tampering, not a legacy gap.

    The first version counted every unsealed row and continued, so a trail whose last row had
    its seal removed still verified - and the last row is the first one an incident review
    reads.
    """
    await _seed(db_session, 3)
    rows = (await db_session.execute(select(AuditLog).order_by(AuditLog.id))).scalars().all()
    rows[-1].entry_hash = None
    await db_session.commit()

    ok, bad_id, reason, _unsealed = await verify_audit_chain(db_session)
    assert not ok
    assert bad_id == rows[-1].id
    assert "unsealed" in reason


async def test_the_demo_seed_seals_its_closure_rows(db_session, tmp_path, monkeypatch):
    """A fresh demo install verifies: the seed writes through the one sealing writer.

    It used to insert AuditLog objects directly for its ``violation.resolved`` rows, so 61 of
    313 rows carried no seal and scripts/verify_audit_chain.py printed BROKEN on data the
    product had just written itself.
    """
    import pytest
    from sqlalchemy import text

    from app.core.config import settings
    from app.demo import seed_demo

    if db_session.bind.dialect.name == "postgresql":
        # Only a non-UTF8 cluster is a real limitation: there varchar(n) counts bytes, and the
        # demo's Arabic names are longer in bytes than in characters. Skipping on "PostgreSQL"
        # as a category hid the check on every cluster that would actually run it.
        encoding = (await db_session.execute(text("SHOW server_encoding"))).scalar() or ""
        if encoding.upper().replace("-", "") != "UTF8":
            pytest.skip(f"server_encoding is {encoding}; varchar(n) counts bytes there")

    frames = tmp_path / "frames"
    monkeypatch.setattr(settings, "FRAMES_DIR", str(frames))

    class _SharedSession:
        def __call__(self):
            class _Context:
                async def __aenter__(self):
                    return db_session

                async def __aexit__(self, *_exc) -> bool:
                    return False

            return _Context()

    await seed_demo(
        anchor=None,
        session_factory=_SharedSession(),
        frames_dir=frames,
        app_env="dev",
    )
    ok, bad_id, reason, unsealed = await verify_audit_chain(db_session)
    assert ok, (bad_id, reason)
    assert unsealed == 0


async def test_the_verifier_cli_passes_a_legacy_prefix_and_fails_a_broken_chain(monkeypatch):
    """A legacy prefix exits 0 with its count; a removed seal exits non-zero.

    A check that fails on every upgraded install forever is a check nobody can act on. After
    the verifier's fix, ok=True with unsealed>0 can only be the prefix before the first seal;
    every removed seal is ok=False.
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "verify_audit_chain_script", "scripts/verify_audit_chain.py"
    )
    assert spec and spec.loader
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    class _Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_exc) -> bool:
            return False

    monkeypatch.setattr(script, "AsyncSessionLocal", lambda: _Session())

    async def legacy_prefix(_session):
        return True, None, "the sealed trail is intact; 1 legacy row", 1

    async def fully_sealed(_session):
        return True, None, "the trail is intact", 0

    async def removed_seal(_session):
        return False, 7, "an unsealed row follows a sealed one; its seal was removed", 0

    monkeypatch.setattr(script, "verify_audit_chain", legacy_prefix)
    assert await script.main() == 0
    monkeypatch.setattr(script, "verify_audit_chain", fully_sealed)
    assert await script.main() == 0
    monkeypatch.setattr(script, "verify_audit_chain", removed_seal)
    assert await script.main() == 1


async def test_the_first_sealed_row_failing_names_the_key_before_an_edit(db_session):
    """A rotated chain key and an edited first row look identical; the verifier says so.

    Nothing here can tell them apart without a fingerprint scheme, so the message names the
    key first: on an install that changed AUDIT_CHAIN_KEY (or the JWT_SECRET it falls back to)
    every seal fails from the first one, and that is an operational fact, not tampering.
    """
    await _seed(db_session, 2)
    rows = (await db_session.execute(select(AuditLog).order_by(AuditLog.id))).scalars().all()
    rows[0].details = {"edited": True}
    await db_session.commit()

    ok, bad_id, reason, _unsealed = await verify_audit_chain(db_session)
    assert not ok
    assert bad_id == rows[0].id
    assert "chain key may have changed" in reason
    assert "edited" in reason
