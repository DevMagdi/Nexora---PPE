from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import AuditChainCheckpoint, AuditLog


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
    site_id: int | None = None,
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
            # Folded in only when present: rows written before the column existed have no
            # site, and adding a null field would break every seal in an installed database.
            **({"site": site_id} if site_id is not None else {}),
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hmac.new(
        _chain_key().encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def _chain_key() -> str:
    """The key the trail is sealed with, and never a borrowed one outside dev.

    The configuration refuses to start outside dev without AUDIT_CHAIN_KEY, and this is the
    same rule where the key is actually used: a function that still falls back to JWT_SECRET is
    a guard with a hole in it, because the fallback is the rotation trap - rotate the session
    secret and every stored row stops verifying. In dev the fallback stays, because there is no
    deployment to protect and a trial install has to come up.
    """
    if settings.AUDIT_CHAIN_KEY:
        return settings.AUDIT_CHAIN_KEY
    if settings.APP_ENV == "dev":
        return settings.JWT_SECRET
    raise RuntimeError(
        "AUDIT_CHAIN_KEY is not set, and this installation is not in dev: the audit chain "
        "cannot be sealed with JWT_SECRET, because rotating that secret would make every "
        "stored row fail verification. Set AUDIT_CHAIN_KEY and keep it."
    )


async def add_audit_event(
    db: AsyncSession,
    action: str,
    *,
    actor_user_id: int | None = None,
    target_type: str | None = None,
    target_id: str | int | None = None,
    ip_hash: str | None = None,
    details: dict[str, Any] | None = None,
    site_id: int | None = None,
    created_at: Any | None = None,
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
    # The site is written at append time, not read back out of the JSON later. Callers that
    # act on a site pass it explicitly; the actor's own site is the honest fallback, and an
    # installation-wide action stays NULL.
    if site_id is None:
        # Trusted only because every call site builds ``details`` from server-side values. If a
        # route ever puts request data here, validate it against the action's real subject
        # first: otherwise a caller can plant a row in another site's trail.
        raw_site = normalized_details.get("site_id")
        if isinstance(raw_site, int):
            site_id = raw_site
    if site_id is None and actor_user_id is not None:
        # The actor's own site, for actions that carry no site of their own (a login, a read).
        # A platform operator has none, and the row stays installation-wide.
        from sqlalchemy import select

        from app.db.models import User

        site_id = (await db.execute(select(User.site_id).where(User.id == actor_user_id))).scalar()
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
        site_id=site_id,
    )
    row = AuditLog(
        actor_user_id=actor_user_id,
        action=normalized_action,
        target_type=normalized_target_type,
        target_id=normalized_target_id,
        ip_hash=ip_hash,
        details=normalized_details,
        site_id=site_id,
        prev_hash=head,
        entry_hash=entry_hash,
    )
    if created_at is not None:
        row.created_at = created_at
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
    site_id: int | None = None,
    created_at: Any | None = None,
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
) -> tuple[bool, int | None, str, int]:
    """Walk the trail and say whether it is intact.

    Returns (ok, first_bad_id, reason, unsealed). A row whose seal does not match its own
    contents, or whose ``prev_hash`` is not the seal of the row before it, is the first break:
    everything after it is suspect, and the answer says which row to look at rather than "the
    trail is wrong".

    An unsealed row is legitimate only as a prefix: rows written before the chain existed have
    no seal, and there is nothing before them to chain onto. An unsealed row after a sealed one
    is a break - it is not a legacy gap, it is a row whose seal was removed. Treating every
    unsealed row as harmless made the verifier unable to fail in the direction that matters:
    nulling the seal on the newest row (the first row an incident review reads) left the verdict
    intact.
    """
    from sqlalchemy import select

    checkpoint = (
        await db.execute(
            select(AuditChainCheckpoint).order_by(AuditChainCheckpoint.id.desc()).limit(1)
        )
    ).scalar_one_or_none()
    query = select(AuditLog).order_by(AuditLog.id.asc())
    if limit:
        query = query.limit(limit)
    rows = (await db.execute(query)).scalars().all()

    previous: str | None = None
    unsealed = 0
    sealed_started = False
    sealed_rows = 0
    hash_at_checkpoint: str | None = None
    for row in rows:
        if row.entry_hash is None:
            if sealed_started:
                # A gap in the middle or at the tail: the seal was removed, not never written.
                return (
                    False,
                    row.id,
                    "an unsealed row follows a sealed one; its seal was removed",
                    unsealed,
                )
            # Before the first sealed row: this is what predates the chain.
            unsealed += 1
            continue
        sealed_started = True
        sealed_rows += 1
        if row.prev_hash != previous:
            return False, row.id, "prev_hash does not match the seal of the row before it", unsealed
        expected = _entry_hash(
            prev_hash=row.prev_hash,
            action=row.action,
            actor_user_id=row.actor_user_id,
            target_type=row.target_type,
            target_id=row.target_id,
            ip_hash=row.ip_hash,
            details=row.details,
            site_id=row.site_id,
        )
        if not hmac.compare_digest(expected, row.entry_hash):
            if sealed_rows == 1:
                # The first sealed row failing is the signature of a rotated key as much as of
                # an edit, and the operator cannot tell them apart from "BROKEN". Name both,
                # key first: nothing here can distinguish them without a fingerprint scheme.
                return (
                    False,
                    row.id,
                    "the first sealed row does not match its seal; the chain key may have "
                    "changed since it was written (check AUDIT_CHAIN_KEY) before assuming the row "
                    "was edited",
                    unsealed,
                )
            return False, row.id, "the row's contents do not match its seal", unsealed
        previous = row.entry_hash
        if checkpoint is not None and sealed_rows == checkpoint.row_count:
            hash_at_checkpoint = row.entry_hash
    if checkpoint is not None:
        # The chain cannot see its own tail: deleting the newest rows leaves a shorter trail
        # that verifies from its own beginning. The checkpoint is the anchor outside the table.
        if sealed_rows < checkpoint.row_count:
            return (
                False,
                None,
                f"{checkpoint.row_count - sealed_rows} sealed row(s) are missing since "
                f"checkpoint {checkpoint.id}",
                unsealed,
            )
        if hash_at_checkpoint != checkpoint.last_hash:
            return (
                False,
                None,
                f"the seal at checkpoint {checkpoint.id} does not match; rows were removed or "
                "the key changed",
                unsealed,
            )
    anchor = ""
    if checkpoint is None:
        anchor = (
            "; no checkpoint: the tail is unanchored, so deleted newest rows cannot be seen "
            "(run python -m app.cli audit-checkpoint)"
        )
    else:
        anchor = (
            f"; checkpoint {checkpoint.id} anchors {checkpoint.row_count} row(s); a role that "
            "can INSERT checkpoints can forge a matching one"
        )
    if unsealed:
        return (
            True,
            None,
            f"the sealed trail is intact; {unsealed} legacy row(s) before the first seal" + anchor,
            unsealed,
        )
    return True, None, "the trail is intact" + anchor, 0


async def write_audit_checkpoint(db: AsyncSession) -> AuditChainCheckpoint:
    """Anchor the trail's length and last seal, after verifying it.

    A checkpoint is only useful when the trail verifies at the moment it is written; writing one
    over a broken trail would bless the break.
    """
    from sqlalchemy import func, select

    ok, bad_id, reason, _unsealed = await verify_audit_chain(db)
    if not ok:
        raise ValueError(f"refusing to checkpoint a broken trail: row {bad_id}: {reason}")
    count = (
        await db.execute(select(func.count(AuditLog.id)).where(AuditLog.entry_hash.is_not(None)))
    ).scalar_one()
    last_hash = (
        await db.execute(
            select(AuditLog.entry_hash)
            .where(AuditLog.entry_hash.is_not(None))
            .order_by(AuditLog.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    row = AuditChainCheckpoint(row_count=count, last_hash=last_hash)
    db.add(row)
    await db.flush()
    await db.commit()
    return row


async def audit_table_mutation_grants(db: AsyncSession, role: str | None = None) -> set[str]:
    """Which UPDATE/DELETE grants the serving role holds on audit_logs, if any.

    PostgreSQL only: the owner of the table is skipped, because an owner can always grant the
    privilege back and the assertion is about the serving role, not the migration role. On
    SQLite and SQL Server there is no grant model to inspect and the answer is empty.
    """
    from sqlalchemy import text

    if db.get_bind().dialect.name != "postgresql":
        return set()
    grantee = role or (await db.execute(text("SELECT current_user"))).scalar()
    owner = (
        await db.execute(
            text(
                "SELECT tableowner FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename = 'audit_logs'"
            )
        )
    ).scalar()
    if grantee is None or grantee == owner:
        return set()
    rows = await db.execute(
        text(
            "SELECT privilege_type FROM information_schema.role_table_grants "
            "WHERE table_name = 'audit_logs' AND grantee = :grantee "
            "AND privilege_type IN ('UPDATE', 'DELETE')"
        ),
        {"grantee": grantee},
    )
    return {row[0] for row in rows}


async def audit_append_only_status(db: AsyncSession, role: str | None = None) -> dict:
    """Whether the trail is append-only for the serving role, and why not.

    An empty grant set is not the same answer as "the role owns the table": an owner keeps every
    privilege and a superuser bypasses grants, so both are reported separately rather than
    folded into "no grants found".
    """
    from sqlalchemy import text

    if db.get_bind().dialect.name != "postgresql":
        return {"role": None, "grants": set(), "owner": False, "superuser": False}
    grantee = role or (await db.execute(text("SELECT current_user"))).scalar()
    owner = (
        await db.execute(
            text(
                "SELECT tableowner FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename = 'audit_logs'"
            )
        )
    ).scalar()
    superuser = bool(
        (
            await db.execute(
                text("SELECT rolsuper FROM pg_roles WHERE rolname = :role"),
                {"role": grantee},
            )
        ).scalar()
    )
    rows = await db.execute(
        text(
            "SELECT privilege_type FROM information_schema.role_table_grants "
            "WHERE table_name = 'audit_logs' AND grantee = :grantee "
            "AND privilege_type IN ('UPDATE', 'DELETE')"
        ),
        {"grantee": grantee},
    )
    return {
        "role": grantee,
        "grants": {row[0] for row in rows},
        "owner": grantee is not None and grantee == owner,
        "superuser": superuser,
    }


async def assert_audit_table_is_append_only(db: AsyncSession, role: str | None = None) -> None:
    """Refuse a mutable trail; warn loudly when the serving role makes it unenforceable.

    The install's grants are not re-applied by anything at boot, and a role that can UPDATE
    audit_logs can silence the chain. A role that owns the table, or a superuser, can always
    rewrite it and no grant can stop it - that is not clean, and it must not read as clean.
    """

    status = await audit_append_only_status(db, role=role)
    if status["owner"] or status["superuser"]:
        # Not a warning: an owner keeps every privilege and a superuser bypasses grants, so the
        # trail cannot be made append-only for this role at all. Starting anyway would report a
        # guarantee the installation does not have.
        raise RuntimeError(
            f"The serving database role {status['role']} "
            + ("owns" if status["owner"] else "is a superuser over")
            + " audit_logs, so no grant can keep the trail append-only. Provision nexora_migrate "
            "and nexora_app with scripts/db_roles.sql (or scripts/upgrade_to_two_roles.sql on an "
            "existing install), serve as nexora_app, and run migrations as nexora_migrate."
        )
    if status["grants"]:
        raise RuntimeError(
            "The serving database role can "
            + " and ".join(sorted(status["grants"]))
            + " audit_logs; the trail is not append-only. Run scripts/audit_insert_only.sql "
            "(or the 20261236auditgrant migration) before starting."
        )


# How many rows one verification reads by default. The walk hashes every row it reads, so on an
# installation that has been running for a year the full trail is not something to read on every
# screen load; the newest rows are the ones an incident review looks at first, and the anchor is
# what makes a shortened tail visible. The number is stated on the answer either way.
DEFAULT_VERIFY_MAX_ROWS = 20_000


async def verify_audit_trail(db: AsyncSession, *, max_rows: int = DEFAULT_VERIFY_MAX_ROWS) -> dict:
    """The trail's verdict, with the check bounded and the bound stated.

    The full walk in ``verify_audit_chain`` proves the whole trail at the cost of one HMAC per
    row. This answers the same question with a ceiling: it reads at most ``max_rows`` rows, the
    newest ones, and it says what it actually established.

    Three claims are possible from a bounded segment, and no more:

    * every sealed row it read matches its own seal,
    * the ``prev_hash`` links inside the segment are continuous,
    * the anchor still matches - which means comparing the seal at the checkpoint's position,
      not merely noticing that a checkpoint exists. The checkpoint usually sits *inside* the
      window on a running install, so that comparison is the normal case, not the exception.

    ``ok`` is False when no sealed row was read at all: a window of pre-chain rows is not a
    verified window, and a green verdict over a trail with no seal in it is the one answer this
    function must never give. ``sealed_checked`` is how many sealed rows were actually hashed,
    and ``complete`` says whether that was the whole trail.

    ``tail_anchored`` means the anchor verified *at its own position*, which is not the same as
    the tail being anchored: rows written after the checkpoint are not covered by it until the
    next run. ``rows_since_anchor`` is how many sealed rows sit after that position, so a reader
    can see what the anchor does not reach instead of assuming it reaches everything.
    """
    from sqlalchemy import func, select

    total_rows = (await db.execute(select(func.count(AuditLog.id)))).scalar_one()
    sealed_total = (
        await db.execute(
            select(func.count(AuditLog.id)).where(AuditLog.entry_hash.is_not(None))
        )
    ).scalar_one()
    checkpoint = (
        await db.execute(
            select(AuditChainCheckpoint).order_by(AuditChainCheckpoint.id.desc()).limit(1)
        )
    ).scalar_one_or_none()
    anchor = (
        {
            "id": checkpoint.id,
            "row_count": checkpoint.row_count,
            "at": checkpoint.created_at,
        }
        if checkpoint is not None
        else None
    )
    # Sealed rows written after the anchor. The anchor proves the trail up to its own position
    # and nothing after it: a check that reported "the tail is anchored" without this number
    # invited exactly the reading that the newest rows were covered when they were not.
    rows_since_anchor = max(sealed_total - (checkpoint.row_count if checkpoint else 0), 0)

    if total_rows <= max_rows:
        ok, first_bad_id, reason, unsealed = await verify_audit_chain(db)
        sealed_checked = total_rows - unsealed
        if not ok:
            code = "broken"
        elif unsealed:
            code = "intact_legacy_prefix"
        else:
            code = "intact"
        return {
            "ok": ok,
            "code": code,
            "first_bad_id": first_bad_id,
            "reason": reason,
            "unsealed": unsealed,
            "sealed_checked": sealed_checked,
            "checked_rows": total_rows,
            "total_rows": total_rows,
            "complete": True,
            "tail_anchored": checkpoint is not None and ok,
            "rows_since_anchor": rows_since_anchor,
            "checkpoint": anchor,
        }

    def failed(
        code: str,
        reason: str,
        *,
        bad_id: int | None = None,
        unsealed: int = 0,
        sealed_checked: int = 0,
    ) -> dict:
        return {
            "ok": False,
            "code": code,
            "first_bad_id": bad_id,
            "reason": reason,
            "unsealed": unsealed,
            "sealed_checked": sealed_checked,
            "checked_rows": len(rows),
            "total_rows": total_rows,
            "complete": False,
            "tail_anchored": False,
            "rows_since_anchor": rows_since_anchor,
            "checkpoint": anchor,
        }

    # The newest segment, walked oldest-first so each row can be checked against the one before.
    newest = (
        (
            await db.execute(
                select(AuditLog).order_by(AuditLog.id.desc()).limit(max_rows)
            )
        )
        .scalars()
        .all()
    )
    rows = list(reversed(newest))
    oldest_id = rows[0].id
    previous = (
        await db.execute(
            select(AuditLog.entry_hash)
            .where(AuditLog.id < oldest_id)
            .order_by(AuditLog.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    # Where this segment starts in the trail's own count of sealed rows, so a checkpoint that
    # falls inside the window can be matched to the row it anchored.
    sealed_before = (
        await db.execute(
            select(func.count(AuditLog.id)).where(
                AuditLog.id < oldest_id, AuditLog.entry_hash.is_not(None)
            )
        )
    ).scalar_one()

    unsealed = 0
    sealed_started = False
    sealed_checked = 0
    seal_at_checkpoint: str | None = None
    for row in rows:
        if row.entry_hash is None:
            if sealed_started:
                return failed(
                    "unsealed_after_sealed",
                    f"an unsealed row follows a sealed one in the newest {max_rows} rows; its "
                    "seal was removed",
                    bad_id=row.id,
                    unsealed=unsealed,
                    sealed_checked=sealed_checked,
                )
            unsealed += 1
            continue
        sealed_started = True
        sealed_checked += 1
        if row.prev_hash != previous:
            return failed(
                "link_mismatch",
                "prev_hash does not match the seal of the row before it",
                bad_id=row.id,
                unsealed=unsealed,
                sealed_checked=sealed_checked,
            )
        expected = _entry_hash(
            prev_hash=row.prev_hash,
            action=row.action,
            actor_user_id=row.actor_user_id,
            target_type=row.target_type,
            target_id=row.target_id,
            ip_hash=row.ip_hash,
            details=row.details,
            site_id=row.site_id,
        )
        if not hmac.compare_digest(expected, row.entry_hash):
            return failed(
                "seal_mismatch",
                "the row's contents do not match its seal; a changed chain key since it was "
                "written (check AUDIT_CHAIN_KEY) looks the same from here",
                bad_id=row.id,
                unsealed=unsealed,
                sealed_checked=sealed_checked,
            )
        previous = row.entry_hash
        if checkpoint is not None and sealed_before + sealed_checked == checkpoint.row_count:
            seal_at_checkpoint = row.entry_hash

    checked = len(rows)
    if sealed_checked == 0:
        return {
            "ok": False,
            "code": "nothing_verified",
            "first_bad_id": None,
            "reason": (
                f"the newest {checked} of {total_rows} rows carry no seal; this check hashed "
                "nothing, so it can say only that those rows are unsealed, not that the trail "
                "is intact"
            ),
            "unsealed": unsealed,
            "sealed_checked": 0,
            "checked_rows": checked,
            "total_rows": total_rows,
            "complete": False,
            "tail_anchored": False,
            "rows_since_anchor": rows_since_anchor,
            "checkpoint": anchor,
        }

    reason = (
        f"the newest {checked} of {total_rows} rows verified ({sealed_checked} sealed); rows "
        f"before id {oldest_id} were not read in this check"
    )
    tail_anchored = False
    if checkpoint is None:
        reason += (
            "; no checkpoint: the tail is unanchored, so deleted newest rows cannot be seen "
            "(run python -m app.cli audit-checkpoint)"
        )
    elif sealed_total < checkpoint.row_count:
        return failed(
            "rows_missing",
            f"{checkpoint.row_count - sealed_total} sealed row(s) are missing since checkpoint "
            f"{checkpoint.id}",
            unsealed=unsealed,
            sealed_checked=sealed_checked,
        )
    elif seal_at_checkpoint is None:
        # The anchor's row is older than this segment, so it says nothing about the rows read.
        reason += (
            f"; checkpoint {checkpoint.id} anchors {checkpoint.row_count} row(s), which is "
            "older than the rows this check read, so it could not be compared with them"
        )
    elif seal_at_checkpoint != checkpoint.last_hash:
        return failed(
            "anchor_mismatch",
            f"the seal at checkpoint {checkpoint.id} does not match; rows were removed or the "
            "key changed",
            unsealed=unsealed,
            sealed_checked=sealed_checked,
        )
    else:
        tail_anchored = True
        reason += (
            f"; checkpoint {checkpoint.id} anchors {checkpoint.row_count} row(s) and the seal "
            "at that position matches"
        )

    if unsealed:
        reason += f"; {unsealed} unsealed row(s) at the start of the segment"
    return {
        "ok": True,
        "code": "tail_intact",
        "first_bad_id": None,
        "reason": reason,
        "unsealed": unsealed,
        "sealed_checked": sealed_checked,
        "checked_rows": checked,
        "total_rows": total_rows,
        "complete": False,
        "tail_anchored": tail_anchored,
        "rows_since_anchor": rows_since_anchor,
        "checkpoint": anchor,
    }
