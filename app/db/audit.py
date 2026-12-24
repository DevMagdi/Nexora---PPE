from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import AuditLog


def hash_identifier(value: str) -> str:
    """One-way, keyed identifier suitable for audit metadata without storing raw IPs."""
    return hmac.new(
        settings.JWT_SECRET.encode("utf-8"),
        value.encode("utf-8", errors="replace"),
        hashlib.sha256,
    ).hexdigest()


def _entry_hash(
    *,
    prev_hash: str | None,
    action: str,
    actor_user_id: int | None,
    target_type: str | None,
    target_id: str | None,
    ip_hash: str | None,
    details: dict[str, Any],
) -> str:
    """One row's place in the chain: HMAC over the row and the row before it.

    Keyed with a secret the database does not hold, so somebody who can write rows - a stolen
    application account, a dump edited on a laptop - cannot produce a chain that verifies.
    """
    payload = json.dumps(
        {
            "prev": prev_hash or "",
            "action": action,
            "actor": actor_user_id,
            "target_type": target_type,
            "target_id": target_id,
            "ip_hash": ip_hash,
            "details": details,
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hmac.new(
        (settings.AUDIT_CHAIN_KEY or settings.JWT_SECRET).encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


async def add_audit_event(
    db: AsyncSession,
    action: str,
    *,
    actor_user_id: int | None = None,
    target_type: str | None = None,
    target_id: str | int | None = None,
    ip_hash: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append one audit row, linked to the row before it.

    The chain head lives in a single row that every writer locks (`FOR UPDATE`) before it
    reads and updates it, so two concurrent requests cannot both chain onto the same entry and
    fork the trail. The lock is on the database, not in this process: a second worker, or a
    restart, picks up exactly where the last writer stopped.
    """
    from sqlalchemy import text

    safe_details = details or {}
    # A strict JSON round-trip prevents accidental non-serializable data and
    # rejects custom encoder hooks from user-controlled values.
    normalized_details = json.loads(json.dumps(safe_details, ensure_ascii=False, default=str))
    normalized_action = action[:100]
    normalized_target_type = target_type[:50] if target_type else None
    normalized_target_id = str(target_id)[:100] if target_id is not None else None

    # The head row is created by the migration; a database built from the models (tests, a
    # fresh development file) has the table but not the row, so make sure it is there.
    await db.execute(
        text(
            "INSERT INTO audit_chain_head (id, last_hash, last_id) "
            "SELECT 1, NULL, NULL WHERE NOT EXISTS "
            "(SELECT 1 FROM audit_chain_head WHERE id = 1)"
        )
    )
    # PostgreSQL gets the row lock; SQLite has no FOR UPDATE and needs none, because a
    # SQLite writer already holds the database write lock for the whole transaction.
    lock = " FOR UPDATE" if db.get_bind().dialect.name == "postgresql" else ""
    head = (
        await db.execute(text(f"SELECT last_hash FROM audit_chain_head WHERE id = 1{lock}"))
    ).scalar()
    entry_hash = _entry_hash(
        prev_hash=head,
        action=normalized_action,
        actor_user_id=actor_user_id,
        target_type=normalized_target_type,
        target_id=normalized_target_id,
        ip_hash=ip_hash,
        details=normalized_details,
    )
    row = AuditLog(
        actor_user_id=actor_user_id,
        action=normalized_action,
        target_type=normalized_target_type,
        target_id=normalized_target_id,
        ip_hash=ip_hash,
        details=normalized_details,
        prev_hash=head,
        entry_hash=entry_hash,
    )
    db.add(row)
    await db.flush()
    await db.execute(
        text("UPDATE audit_chain_head SET last_hash = :h, last_id = :i WHERE id = 1"),
        {"h": entry_hash, "i": row.id},
    )


async def record_read_event(
    action: str,
    db: AsyncSession | None = None,
    *,
    actor_user_id: int | None = None,
    target_type: str | None = None,
    target_id: str | int | None = None,
    ip_hash: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Write one audit row for a read, on its own short session.

    A GET route should not commit the request's transaction to leave a trace of itself: the
    read may be sharing that transaction with a caller that is mid-flight. This opens its own
    session, writes, and closes, so recording who looked never changes what the read returns.
    """
    from app.core.logging import get_logger
    from app.db.session import AsyncSessionLocal

    async def _write(session: AsyncSession) -> None:
        await add_audit_event(
            session,
            action,
            actor_user_id=actor_user_id,
            target_type=target_type,
            target_id=target_id,
            ip_hash=ip_hash,
            details=details,
        )
        await session.commit()

    try:
        if db is not None:
            await _write(db)
            return
        async with AsyncSessionLocal() as session:
            await _write(session)
    except Exception:  # never fail a read because its audit row could not be written
        get_logger(__name__).warning("audit write failed for %s", action)


async def verify_audit_chain(
    db: AsyncSession, *, limit: int | None = None
) -> tuple[bool, int | None, str]:
    """Walk the trail and say whether it is intact.

    Returns (ok, first_bad_id, reason). A row whose seal does not match its own contents, or
    whose `prev_hash` is not the seal of the row before it, is the first break: everything
    after it is suspect, and the answer says which row to look at rather than "the trail is
    wrong".
    """
    from sqlalchemy import select

    query = select(AuditLog).order_by(AuditLog.id.asc())
    if limit:
        query = query.limit(limit)
    rows = (await db.execute(query)).scalars().all()

    previous: str | None = None
    for row in rows:
        if row.entry_hash is None:
            # Written before the chain existed: the verifier says so instead of pretending.
            return False, row.id, "row predates the chain and carries no seal"
        if row.prev_hash != previous:
            return False, row.id, "prev_hash does not match the seal of the row before it"
        expected = _entry_hash(
            prev_hash=row.prev_hash,
            action=row.action,
            actor_user_id=row.actor_user_id,
            target_type=row.target_type,
            target_id=row.target_id,
            ip_hash=row.ip_hash,
            details=row.details,
        )
        if not hmac.compare_digest(expected, row.entry_hash):
            return False, row.id, "the row's contents do not match its seal"
        previous = row.entry_hash
    return True, None, "the trail is intact"
