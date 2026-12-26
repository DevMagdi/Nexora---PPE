"""The verifier's verdict, over HTTP and with its bound stated.

The console shows the trail and the verdict side by side, so the route has to answer two
questions honestly: what the verifier found, and how much of the trail that answer covers. A
check that read only the newest rows must not come back as a bare "ok" - the screen would print
it as a statement about the whole record.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, select

from app.api.routes import auth as auth_routes
from app.core.auth import hash_password
from app.db.audit import (
    add_audit_event,
    verify_audit_chain,
    verify_audit_trail,
    write_audit_checkpoint,
)
from app.db.models import AuditLog, User
from tests.support import auth_headers


@pytest.fixture(autouse=True)
def _clear_verdict_cache():
    """The route caches its answer for a minute, keyed by the newest row id."""
    auth_routes._verdict_cache.update(key=None, verdict=None, computed_at=None)


async def _seed(db, count: int = 4) -> None:
    for index in range(count):
        await add_audit_event(db, "test.event", target_type="test", target_id=index)
    await db.commit()


async def _account(db, name: str, role: str) -> User:
    user = User(
        username=name,
        role=role,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def test_the_verdict_needs_the_capability_that_reads_the_trail(test_client, db_session):
    viewer = await _account(db_session, "verify-viewer", "viewer")
    refused = await test_client.get(
        "/api/v1/auth/audit-log/verify", headers=await auth_headers(db_session, viewer)
    )
    assert refused.status_code == 403


async def test_the_route_answers_with_the_verifiers_own_verdict(test_client, db_session):
    await _seed(db_session, 4)
    checkpoint = await write_audit_checkpoint(db_session)

    first = await test_client.get("/api/v1/auth/audit-log/verify")
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["ok"] is True
    assert body["complete"] is True
    assert body["tail_anchored"] is True
    assert body["checkpoint"]["id"] == checkpoint.id
    assert body["checkpoint"]["row_count"] == 4
    assert body["checked_rows"] == body["total_rows"] == 4
    assert body["code"] == "intact"
    assert body["sealed_checked"] == 4
    assert body["cached"] is False
    assert body["computed_at"]

    # A second read inside the window is the same answer, marked as reused rather than
    # recomputed - the screen prints when it was computed, so a reused answer is not a lie.
    second = (await test_client.get("/api/v1/auth/audit-log/verify")).json()
    assert second["cached"] is True
    assert second["computed_at"] == body["computed_at"]

    # A deep read inside the walk floor is answered with the same verdict, marked reused: the
    # floor is what stops one account hashing 20,000 rows per request.
    inside_floor = (
        await test_client.get("/api/v1/auth/audit-log/verify", params={"deep": "true"})
    ).json()
    assert inside_floor["cached"] is True
    assert inside_floor["computed_at"] == body["computed_at"]

    # Past the floor, a deep read recomputes.
    auth_routes._verdict_cache["walked_at"] = body["computed_at"] and (
        datetime.fromisoformat(body["computed_at"]) - timedelta(seconds=11)
    )
    deep = (
        await test_client.get("/api/v1/auth/audit-log/verify", params={"deep": "true"})
    ).json()
    assert deep["cached"] is False


async def test_the_route_reports_a_broken_trail_instead_of_a_clean_one(test_client, db_session):
    await _seed(db_session, 3)
    row = (
        (await db_session.execute(select(AuditLog).order_by(AuditLog.id).limit(1))).scalar_one()
    )
    row.details = {"edited": True}
    await db_session.commit()

    body = (
        await test_client.get("/api/v1/auth/audit-log/verify", params={"deep": "true"})
    ).json()
    assert body["ok"] is False
    assert body["first_bad_id"] == row.id


async def test_a_bounded_check_says_how_much_of_the_trail_it_read(db_session):
    await _seed(db_session, 6)
    await write_audit_checkpoint(db_session)

    verdict = await verify_audit_trail(db_session, max_rows=3)
    assert verdict["ok"] is True
    assert verdict["complete"] is False
    assert verdict["checked_rows"] == 3
    assert verdict["total_rows"] == 6
    assert "newest 3 of 6" in verdict["reason"]
    assert "were not read" in verdict["reason"]


async def test_a_bounded_check_still_sees_a_tail_deleted_after_the_anchor(db_session):
    await _seed(db_session, 6)
    await write_audit_checkpoint(db_session)
    newest = (
        (await db_session.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(1)))
        .scalars()
        .one()
    )
    await db_session.execute(delete(AuditLog).where(AuditLog.id == newest.id))
    await db_session.commit()

    verdict = await verify_audit_trail(db_session, max_rows=3)
    assert verdict["ok"] is False
    assert "missing since checkpoint" in verdict["reason"]


async def test_a_bounded_check_catches_an_edit_inside_the_segment(db_session):
    await _seed(db_session, 6)
    newest_two = (
        (await db_session.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(2)))
        .scalars()
        .all()
    )
    edited = newest_two[-1]
    edited.details = {"edited": True}
    await db_session.commit()

    verdict = await verify_audit_trail(db_session, max_rows=3)
    assert verdict["ok"] is False
    assert verdict["first_bad_id"] == edited.id


async def test_without_an_anchor_the_verdict_says_the_tail_is_unanchored(db_session):
    await _seed(db_session, 4)
    verdict = await verify_audit_trail(db_session, max_rows=2)
    assert verdict["ok"] is True
    assert verdict["tail_anchored"] is False
    assert "no checkpoint" in verdict["reason"]


async def test_an_anchor_older_than_the_segment_is_not_counted_as_anchoring_it(db_session):
    await _seed(db_session, 4)
    await write_audit_checkpoint(db_session)
    # Four more rows: the anchor now covers only the first half of the trail, which a check
    # that reads the newest three rows cannot compare against.
    await _seed(db_session, 4)

    verdict = await verify_audit_trail(db_session, max_rows=3)
    assert verdict["ok"] is True
    assert verdict["tail_anchored"] is False
    assert "older than the rows this check read" in verdict["reason"]


async def test_a_checkpoint_inside_the_window_is_compared_not_skipped(db_session):
    """The normal shape on a running install: the anchor sits inside the rows the check reads.

    The verifier used to compare the anchor only when nothing had been appended since it, which
    is the one case that never happens in normal running - so a forged or edited checkpoint went
    unnoticed while the full walk caught it.
    """
    await _seed(db_session, 10)
    checkpoint = await write_audit_checkpoint(db_session)
    await _seed(db_session, 10)

    verdict = await verify_audit_trail(db_session, max_rows=15)
    assert verdict["ok"] is True
    assert verdict["tail_anchored"] is True
    # The anchor verified at its own position, and ten sealed rows were written after it: the
    # number that stops "anchored" being read as "the tail is covered".
    assert verdict["rows_since_anchor"] == 10
    assert "the seal at that position matches" in verdict["reason"]

    checkpoint.last_hash = "0" * 64
    await db_session.commit()

    bounded = await verify_audit_trail(db_session, max_rows=15)
    full = await verify_audit_chain(db_session)
    assert bounded["ok"] is False, bounded["reason"]
    assert bounded["code"] == "anchor_mismatch"
    assert full[0] is False


async def test_a_window_with_no_sealed_row_is_not_reported_as_verified(db_session):
    """A trail of pre-chain rows is not a verified trail, however many rows were read.

    The shape this is for is an upgrade carrying more than 20,000 unsealed rows: the whole
    window is unsealed, and "ok" over it would be a green verdict on a trail with no seal in it.
    """
    for index in range(6):
        db_session.add(
            AuditLog(
                action="legacy.event",
                actor_user_id=None,
                target_type=None,
                target_id=None,
                ip_hash=None,
                details={},
                entry_hash=None,
                prev_hash=None,
            )
        )
    await db_session.commit()

    verdict = await verify_audit_trail(db_session, max_rows=3)
    assert verdict["ok"] is False
    assert verdict["code"] == "nothing_verified"
    assert verdict["sealed_checked"] == 0
    assert verdict["checked_rows"] == 3
    assert "hashed nothing" in verdict["reason"]
