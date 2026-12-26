"""A violation after the alert: owned, due, closed by a name, escalated once.

The five tests the product promises are here by name, and each one fails without the code it
belongs to:

* closing without an action is refused,
* closing by an account that may not close is refused,
* a violation past its due time escalates exactly once,
* the dashboard counts overdue separately,
* the audit row names the actor and both states.

The rest are the neighbours of those promises: a closed row is never escalated, an
acknowledgement claims ownership, and after an escalation the role it moved to is the one that
can close it.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import select

from app.core.auth import hash_password
from app.db.models import AuditLog, Camera, Site, User, Violation, utc_now
from app.escalation_job import escalate_once
from tests.support import auth_headers


async def _site(db, name: str = "مصنع الصلب") -> Site:
    site = Site(name=name, kind="factory", location="المنطقة الصناعية")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _camera(db, site: Site, name: str = "CAM-01") -> Camera:
    camera = Camera(
        name=name,
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet", "vest"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    return camera


async def _account(
    db, name: str, role: str, site_id: int | None = None, zone: str | None = None
) -> User:
    user = User(
        username=name,
        role=role,
        site_id=site_id,
        zone=zone,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _violation(
    db,
    camera: Camera,
    *,
    minutes_ago: int = 5,
    violation_type: str = "NO-Hardhat",
    zone: str | None = None,
) -> Violation:
    row = Violation(
        camera_id=camera.id,
        violation_type=violation_type,
        zone=zone,
        confidence=0.9,
        timestamp=utc_now() - timedelta(minutes=minutes_ago),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


# --- 1. no closure without an action -----------------------------------------------------


async def test_closing_without_an_action_is_refused(test_client, db_session):
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-no-action", "site_supervisor", site.id)
    headers = await auth_headers(db_session, supervisor)

    for body in ({}, {"action": ""}, {"action": "   "}, {"action": "ab"}):
        response = await test_client.post(
            f"/api/v1/violations/{violation.id}/close", json=body, headers=headers
        )
        assert response.status_code == 422, (body, response.text)

    # The refusal is a refusal: nothing was written, and the record still says open.
    await db_session.refresh(violation)
    assert violation.resolved_at is None
    assert violation.closed_by is None
    assert violation.action_taken is None
    audit = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "violation.closed")))
        .scalars()
        .all()
    )
    assert audit == []


async def test_the_legacy_resolve_route_obeys_the_same_rule(test_client, db_session):
    """An installed console still calls /resolve; it is the same closure, not a way around it."""
    site = await _site(db_session, "مصنع الألمنيوم")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-legacy", "site_supervisor", site.id)
    headers = await auth_headers(db_session, supervisor)

    refused = await test_client.post(f"/api/v1/violations/{violation.id}/resolve", headers=headers)
    assert refused.status_code == 422

    closed = await test_client.post(
        f"/api/v1/violations/{violation.id}/resolve",
        json={"action": "أبلغ المشرف العامل وارتدى الخوذة"},
        headers=headers,
    )
    assert closed.status_code == 200
    body = closed.json()
    assert body["status"] == "closed"
    assert body["closed_by"] == supervisor.id
    assert body["closed_by_name"] == "sup-legacy"
    assert body["action_taken"] == "أبلغ المشرف العامل وارتدى الخوذة"


# --- 2. no closure by an account that may not close --------------------------------------


async def test_closing_by_an_account_that_may_not_close_is_refused(test_client, db_session):
    site = await _site(db_session, "مصنع الغزل")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)

    for index, role in enumerate(("viewer", "auditor", "contractor_user")):
        account = await _account(db_session, f"{role}-{index}", role, site.id)
        headers = await auth_headers(db_session, account)
        response = await test_client.post(
            f"/api/v1/violations/{violation.id}/close",
            json={"action": "أغلقتها بلا صلاحية"},
            headers=headers,
        )
        assert response.status_code == 403, (role, response.text)

    await db_session.refresh(violation)
    assert violation.resolved_at is None
    assert violation.action_taken is None


async def test_after_an_escalation_only_the_role_it_moved_to_can_close(test_client, db_session):
    site = await _site(db_session, "مصنع الدرفلة")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera, minutes_ago=45)
    violation_id = violation.id
    supervisor = await _account(db_session, "sup-moved", "site_supervisor", site.id)
    # The officer is the first role up the chain, and it needs a zone to count as a holder.
    await _account(db_session, "officer-moved", "hse_officer", site.id, zone="A")
    manager = await _account(db_session, "hse-moved", "hse_manager", site.id)
    supervisor_headers = await auth_headers(db_session, supervisor)
    manager_headers = await auth_headers(db_session, manager)

    assert await escalate_once(db_session) != []
    # The sweep writes with a conditional UPDATE, which does not touch an object this session
    # already holds; a real request opens its own session and reads the row fresh.
    db_session.expire_all()

    refused = await test_client.post(
        f"/api/v1/violations/{violation_id}/close",
        json={"action": "حاولت الإغلاق بعد التصعيد"},
        headers=supervisor_headers,
    )
    assert refused.status_code == 403
    assert "hse_officer" in refused.json()["detail"]

    accepted = await test_client.post(
        f"/api/v1/violations/{violation_id}/close",
        json={"action": "أوقف العمل في المنطقة وأعاد تدريب العامل"},
        headers=manager_headers,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "closed"


# --- 3. one escalation, not a loop --------------------------------------------------------


async def test_a_violation_past_its_due_time_escalates_exactly_once(db_session):
    site = await _site(db_session, "مصنع الحديد")
    camera = await _camera(db_session, site)
    # Somebody has to be in the role it moves to: the sweep will not hand a violation to a role
    # with no eligible holder, and an officer account is zone-requiring, so it carries one.
    await _account(db_session, "officer-once", "hse_officer", site.id, zone="A")
    # A bare head falls due in 30 minutes; this one happened 45 minutes ago.
    violation = await _violation(db_session, camera, minutes_ago=45)
    assert violation.severity == "critical"
    assert violation.due_at is not None
    assert violation.responsible_role == "site_supervisor"

    first = await escalate_once(db_session)
    assert [item["violation_id"] for item in first] == [violation.id]
    assert first[0]["from_role"] == "site_supervisor"
    assert first[0]["to_role"] == "hse_officer"

    await db_session.refresh(violation)
    assert violation.escalated_at is not None
    assert violation.escalated_to_role == "hse_officer"
    assert violation.responsible_role == "hse_officer"

    # Second pass, and a third: nothing left to move.
    assert await escalate_once(db_session) == []
    assert await escalate_once(db_session) == []
    await db_session.refresh(violation)
    escalations = (
        (
            await db_session.execute(
                select(AuditLog).where(
                    AuditLog.action == "violation.escalated",
                    AuditLog.target_id == str(violation.id),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(escalations) == 1
    details = escalations[0].details
    assert escalations[0].actor_user_id is None  # the sweep is machinery, not a person
    assert details["before"]["responsible_role"] == "site_supervisor"
    assert details["after"]["responsible_role"] == "hse_officer"
    assert details["after"]["escalated_to_role"] == "hse_officer"
    assert details["minutes_overdue"] >= 15


async def test_a_violation_that_is_not_yet_due_is_not_escalated(db_session):
    site = await _site(db_session, "مصنع الأسمنت")
    camera = await _camera(db_session, site)
    # A vest violation is due in two hours and happened ten minutes ago.
    violation = await _violation(
        db_session, camera, minutes_ago=10, violation_type="NO-Safety Vest"
    )
    assert violation.severity == "high"
    assert await escalate_once(db_session) == []
    await db_session.refresh(violation)
    assert violation.escalated_at is None
    assert violation.responsible_role == "site_supervisor"


async def test_a_closed_violation_is_never_escalated(db_session):
    site = await _site(db_session, "مصنع الورق")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera, minutes_ago=600)
    violation.resolved_at = utc_now()
    violation.closed_by = 1
    violation.action_taken = "أُغلق قبل التصعيد"
    await db_session.commit()

    assert await escalate_once(db_session) == []
    await db_session.refresh(violation)
    assert violation.escalated_at is None


# --- the queue answers, and it answers quickly -------------------------------------------


async def test_the_queue_answers_inside_a_budget_for_every_role(test_client, db_session):
    """A screen that never loads is worse than one that says no: this fails if it hangs.

    The bound is generous - the endpoint answers in milliseconds - because the point is not a
    performance target, it is that the request comes back at all. A regression that awaits
    something which never resolves, or that walks a table it should have indexed, fails here
    instead of in a demo.
    """
    site = await _site(db_session, "مصنع الفولاذ")
    camera = await _camera(db_session, site)
    await _violation(db_session, camera, minutes_ago=45)
    await _violation(db_session, camera, minutes_ago=5, violation_type="NO-Gloves")

    for role, expected in (
        ("site_supervisor", 200),
        ("site_admin", 200),
        ("hse_manager", 200),
        ("viewer", 403),
    ):
        account = await _account(db_session, f"queue-{role}", role, site.id)
        response = await asyncio.wait_for(
            test_client.get(
                "/api/v1/violations/queue", headers=await auth_headers(db_session, account)
            ),
            timeout=5,
        )
        assert response.status_code == expected, (role, response.text)
        if expected == 200:
            body = response.json()
            assert body["counts"]["open"] == 2
            assert body["counts"]["overdue"] == 1
            assert len(body["open"]) == 2


# --- 4. the dashboard counts overdue separately ------------------------------------------


async def test_the_dashboard_counts_overdue_separately(test_client, db_session):
    site = await _site(db_session, "مصنع السيراميك")
    camera = await _camera(db_session, site)
    await _violation(db_session, camera, minutes_ago=45)
    await _violation(db_session, camera, minutes_ago=5, violation_type="NO-Gloves")
    closed = await _violation(db_session, camera, minutes_ago=45, violation_type="NO-Goggles")
    closed.resolved_at = utc_now()
    await db_session.commit()

    response = await test_client.get("/api/v1/dashboard", params={"range": "24h"})
    assert response.status_code == 200
    body = response.json()
    assert body["overdue_events"] == 1
    assert body["open_events"] == 2
    assert body["total_events"] == 3

    # The overdue count is not a window: the same event is still owed when the screen shows
    # seven days, and an event outside the window is still counted as overdue.
    week = (await test_client.get("/api/v1/dashboard", params={"range": "7d"})).json()
    assert week["overdue_events"] == 1
    await _violation(db_session, camera, minutes_ago=60 * 40, violation_type="NO-Boot")
    week = (await test_client.get("/api/v1/dashboard", params={"range": "7d"})).json()
    assert week["overdue_events"] == 2
    # Still two in the 24 hour view: the forty-hour-old event is outside the window and is
    # counted anyway, because it is still owed.
    day = (await test_client.get("/api/v1/dashboard", params={"range": "24h"})).json()
    assert day["overdue_events"] == 2
    assert day["total_events"] == 3


# --- 5. the audit row names the actor and both states ------------------------------------


async def test_the_audit_row_names_the_actor_and_both_states(test_client, db_session):
    site = await _site(db_session, "مصنع الزجاج")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera, minutes_ago=20)
    supervisor = await _account(db_session, "sup-audit", "site_supervisor", site.id)
    headers = await auth_headers(db_session, supervisor)

    acknowledged = await test_client.post(
        f"/api/v1/violations/{violation.id}/acknowledge", headers=headers
    )
    assert acknowledged.status_code == 200
    closed = await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "أوقف الخط وأحضر خوذة", "evidence": "إعادة فحص الكاميرا بعد 5 دقائق"},
        headers=headers,
    )
    assert closed.status_code == 200, closed.text

    rows = (
        (
            await db_session.execute(
                select(AuditLog)
                .where(
                    AuditLog.target_type == "violation",
                    AuditLog.target_id == str(violation.id),
                )
                .order_by(AuditLog.id)
            )
        )
        .scalars()
        .all()
    )
    actions = [row.action for row in rows]
    assert actions == ["violation.acknowledged", "violation.closed"]

    acknowledgement, closure = rows
    assert acknowledgement.actor_user_id == supervisor.id
    assert acknowledgement.details["before"]["status"] == "open"
    assert acknowledgement.details["after"]["status"] == "acknowledged"
    assert acknowledgement.details["after"]["owner_user_id"] == supervisor.id

    assert closure.actor_user_id == supervisor.id
    assert closure.details["before"]["status"] == "acknowledged"
    assert closure.details["after"]["status"] == "closed"
    assert closure.details["after"]["closed_by"] == supervisor.id
    assert closure.details["after"]["action_taken"] == "أوقف الخط وأحضر خوذة"
    assert closure.details["after"]["closure_evidence"] == "إعادة فحص الكاميرا بعد 5 دقائق"
    assert closure.ip_hash  # the request is identified, not the person's address


async def test_the_closure_reason_is_kept_in_the_trail(test_client, db_session):
    site = await _site(db_session, "مصنع البلاستيك")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-reason", "site_supervisor", site.id)

    response = await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={
            "action": "نُقل العامل إلى منطقة مسموحة",
            "reason": "اللقطة كانت لعامل من مقاول داخل منطقة محظورة",
        },
        headers=await auth_headers(db_session, supervisor),
    )
    assert response.status_code == 200, response.text
    row = (
        (
            await db_session.execute(
                select(AuditLog).where(
                    AuditLog.action == "violation.closed",
                    AuditLog.target_id == str(violation.id),
                )
            )
        )
        .scalars()
        .one()
    )
    assert row.details["reason"] == "اللقطة كانت لعامل من مقاول داخل منطقة محظورة"


# --- the neighbours ----------------------------------------------------------------------


async def test_acknowledging_claims_ownership_and_a_second_account_is_refused(
    test_client, db_session
):
    site = await _site(db_session, "مصنع المسبوكات")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    first = await _account(db_session, "sup-first", "site_supervisor", site.id)
    second = await _account(db_session, "sup-second", "site_supervisor", site.id)

    accepted = await test_client.post(
        f"/api/v1/violations/{violation.id}/acknowledge",
        headers=await auth_headers(db_session, first),
    )
    assert accepted.status_code == 200
    body = accepted.json()
    assert body["status"] == "acknowledged"
    assert body["owner_user_id"] == first.id
    assert body["owner_name"] == "sup-first"
    assert body["is_resolved"] is False

    # The same account asking twice is idempotent; a different one is a conflict, not a
    # silent rewrite of when the incident was seen.
    again = await test_client.post(
        f"/api/v1/violations/{violation.id}/acknowledge",
        headers=await auth_headers(db_session, first),
    )
    assert again.status_code == 200
    conflict = await test_client.post(
        f"/api/v1/violations/{violation.id}/acknowledge",
        headers=await auth_headers(db_session, second),
    )
    assert conflict.status_code == 409


async def test_the_supervisor_queue_answers_the_three_questions(test_client, db_session):
    site = await _site(db_session, "مصنع الصفائح")
    camera = await _camera(db_session, site)
    overdue = await _violation(db_session, camera, minutes_ago=45)
    pending = await _violation(db_session, camera, minutes_ago=5, violation_type="NO-Gloves")
    done = await _violation(db_session, camera, minutes_ago=90, violation_type="NO-Goggles")
    done.resolved_at = utc_now()
    await db_session.commit()
    supervisor = await _account(db_session, "sup-queue", "site_supervisor", site.id)
    headers = await auth_headers(db_session, supervisor)

    response = await test_client.get("/api/v1/violations/queue", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["counts"]["open"] == 2
    assert body["counts"]["overdue"] == 1
    assert body["counts"]["waiting_on_me"] == 2
    assert body["counts"]["unacknowledged"] == 2
    assert body["counts"]["escalated"] == 0
    assert [item["id"] for item in body["overdue"]] == [overdue.id]
    assert sorted(item["id"] for item in body["open"]) == sorted([overdue.id, pending.id])
    assert all(item["is_overdue"] for item in body["overdue"])


async def test_a_closure_after_the_due_time_does_not_escalate_it_retroactively(db_session):
    """Closing late is allowed; the record shows it was late and nobody escalates it after."""
    site = await _site(db_session, "مصنع الأنابيب")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera, minutes_ago=120)
    violation.resolved_at = utc_now()
    violation.closed_by = 2
    violation.action_taken = "أُغلقت متأخرًا"
    await db_session.commit()

    assert await escalate_once(db_session) == []
    await db_session.refresh(violation)
    assert violation.escalated_at is None


async def test_escalation_never_hands_a_row_to_a_role_with_nobody_in_it(test_client, db_session):
    """The invariant: an escalated violation is always visible to at least one account.

    A role is only a place to hand a violation if somebody can act on it. The sweep used to move
    a row exactly one step and assume there was somebody there; on a site whose officer accounts
    carry no zone the row moved to `hse_officer`, which can see nothing, so it looked handled and
    was invisible to everyone. This test holds both halves of the fix: climb past an empty role,
    and stay put when every role above is empty.
    """
    site = await _site(db_session, "مصنع الصفائح")
    camera = await _camera(db_session, site)
    supervisor = await _account(db_session, "sup-chain", "site_supervisor", site.id)
    manager = await _account(db_session, "mgr-chain", "hse_manager", site.id)
    assert supervisor and manager

    # An officer account exists but carries no zone, which is the state the demo was in: the
    # queue denies a zone-requiring account with no zone everything, so it is not a holder.
    await _account(db_session, "officer-nozone", "hse_officer", site.id)

    violation = await _violation(db_session, camera, minutes_ago=45)
    moved = await escalate_once(db_session)

    assert moved, "the row should have climbed to the manager"
    row = next(item for item in moved if item["violation_id"] == violation.id)
    assert row["to_role"] == "hse_manager"
    assert row["skipped_roles"] == ["hse_officer"], row

    await db_session.refresh(violation)
    assert violation.responsible_role == "hse_manager"


async def test_a_row_with_nobody_above_it_stays_where_it_is(test_client, db_session):
    """No eligible holder anywhere above: the row keeps the owner it has, it does not vanish."""
    site = await _site(db_session, "ورشة بلا مشرفين")
    camera = await _camera(db_session, site)
    await _account(db_session, "sup-alone", "site_supervisor", site.id)
    violation = await _violation(db_session, camera, minutes_ago=45)
    before_role = violation.responsible_role

    moved = await escalate_once(db_session)

    assert all(item["violation_id"] != violation.id for item in moved)
    await db_session.refresh(violation)
    assert violation.responsible_role == before_role
    assert violation.escalated_at is None


async def test_an_orphaned_escalation_is_voided_with_a_reason_and_then_resolved(db_session):
    """The correction for rows escalated before the sweep checked for a holder.

    The audit entry comes first and says what was found; the escalation is cleared second; the
    sweep then resolves a role that has somebody in it. The original escalation entry is left
    untouched - the record shows the mistake and the correction, not a tidier past.
    """
    from scripts.reconcile_orphaned_escalations import collect_orphans, void_orphans

    site = await _site(db_session, "مصنع التصحيح")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera, minutes_ago=45)
    # The state the old sweep left behind: escalated to a role whose only account has no zone.
    await _account(db_session, "officer-empty", "hse_officer", site.id)
    violation.responsible_role = "hse_officer"
    violation.escalated_to_role = "hse_officer"
    violation.escalated_at = utc_now()
    violation_id = violation.id
    await db_session.commit()

    orphans, _ = await collect_orphans(db_session)
    assert [row.id for row, _ in orphans] == [violation_id]

    await void_orphans(db_session, orphans)
    await db_session.refresh(violation)
    assert violation.escalated_at is None
    assert violation.escalated_to_role is None

    voided = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.action == "violation.escalation_voided",
                AuditLog.target_id == str(violation_id),
            )
        )
    ).scalars()
    rows = list(voided)
    assert len(rows) == 1
    assert "no active account that can see it" in str(rows[0].details)

    await _account(db_session, "mgr-corrected", "hse_manager", site.id)
    moved = await escalate_once(db_session)
    assert [item["violation_id"] for item in moved] == [violation_id]
    # It climbs from the role it was left in, so the officer is behind it now and the manager is
    # the first role with somebody in it: nothing to skip, and a holder at the end.
    assert moved[0]["to_role"] == "hse_manager"
    assert moved[0]["skipped_roles"] == []


async def test_escalation_moves_an_unclaimed_row_up_the_chain(test_client, db_session):
    """An overdue row nobody has taken moves up; the queues follow the new owner.

    This used to acknowledge first, to prove that the owner stayed on the record through an
    escalation. That rule is gone: an acknowledged row does not escalate at all, because moving
    an incident away from the person working it is interference rather than escalation. What is
    left to prove here is the escalation itself - the row climbs to a role that has somebody,
    and the counts follow it.
    """
    site = await _site(db_session, "مصنع الملكية")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera, minutes_ago=45)
    violation_id = violation.id
    supervisor = await _account(db_session, "sup-owner", "site_supervisor", site.id)
    officer = await _account(db_session, "officer-owner", "hse_officer", site.id, zone="A")
    manager = await _account(db_session, "mgr-owner", "hse_manager", site.id)
    supervisor_headers = await auth_headers(db_session, supervisor)
    manager_headers = await auth_headers(db_session, manager)

    moved = await escalate_once(db_session)
    assert any(item["violation_id"] == violation_id for item in moved)

    await db_session.refresh(violation)
    assert violation.responsible_role == "hse_officer"
    assert violation.owner_user_id is None

    mine_for_supervisor = await test_client.get(
        "/api/v1/violations/queue", headers=supervisor_headers
    )
    assert mine_for_supervisor.json()["counts"]["waiting_on_me"] == 0, mine_for_supervisor.text

    # "Waiting on me" names the person it is waiting on, which is the role the row now sits
    # with - not everyone senior enough to close it. The manager can still close it, and their
    # queue still shows it; they are simply not the one it is waiting on.
    mine_for_officer = await test_client.get(
        "/api/v1/violations/queue", headers=await auth_headers(db_session, officer)
    )
    assert mine_for_officer.json()["counts"]["waiting_on_me"] == 1, mine_for_officer.text

    mine_for_manager = await test_client.get("/api/v1/violations/queue", headers=manager_headers)
    body = mine_for_manager.json()
    assert body["counts"]["waiting_on_me"] == 0, mine_for_manager.text
    shown = [row for row in body["open"] if row["id"] == violation_id]
    assert shown and shown[0]["closeable"] is True, mine_for_manager.text


async def test_closeable_is_per_account_not_per_row(test_client, db_session):
    """The console draws the close button from this flag, so it has to differ by viewer.

    Same row, two accounts: the manager it belongs to can close it, the auditor who may read
    everything cannot. Computed with the same function the close route uses, so the button and
    the API cannot disagree.
    """
    site = await _site(db_session, "مصنع الإغلاق")
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera, minutes_ago=5)
    violation_id = violation.id
    manager = await _account(db_session, "mgr-closeable", "hse_manager", site.id)
    auditor = await _account(db_session, "aud-closeable", "auditor", site.id)
    manager_headers = await auth_headers(db_session, manager)
    auditor_headers = await auth_headers(db_session, auditor)

    as_manager = await test_client.get(
        f"/api/v1/violations/{violation_id}", headers=manager_headers
    )
    as_auditor = await test_client.get(
        f"/api/v1/violations/{violation_id}", headers=auditor_headers
    )
    assert as_manager.status_code == 200, as_manager.text
    assert as_auditor.status_code == 200, as_auditor.text

    assert as_manager.json()["closeable"] is True
    assert as_auditor.json()["closeable"] is False

    refused = await test_client.post(
        f"/api/v1/violations/{violation_id}/close",
        json={"action": "أغلقتها بلا صلاحية"},
        headers=auditor_headers,
    )
    assert refused.status_code == 403, refused.text


# --- 6. a closed row cannot be closed again ----------------------------------------------


async def test_a_second_close_returns_the_stored_closure_and_does_not_overwrite_it(
    test_client, db_session
):
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-double-close", "site_supervisor", site.id)
    headers = await auth_headers(db_session, supervisor)

    first = await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "Guard replaced the helmet"},
        headers=headers,
    )
    assert first.status_code == 200
    first_body = first.json()

    retry = await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "Guard replaced the helmet"},
        headers=headers,
    )
    # A genuine retry - same words - gets the stored row.
    assert retry.status_code == 200

    second = await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "A later writer overwrote the closure"},
        headers=headers,
    )
    # Different words are a conflicting intent, not a retry: 200 here would tell the second
    # closer their action was recorded while the first one's stands.
    assert second.status_code == 409
    await db_session.refresh(violation)
    assert violation.action_taken == "Guard replaced the helmet"
    assert violation.resolved_at.isoformat() == first_body["resolved_at"].rstrip("Z")


# --- 7. reopening keeps the closure it lifts ---------------------------------------------


async def test_a_closed_violation_can_be_reopened_with_a_reason_and_keeps_its_closure(
    test_client, db_session
):
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-reopen", "site_supervisor", site.id)
    headers = await auth_headers(db_session, supervisor)
    await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "Helmet handed out", "evidence": "Photo 12"},
        headers=headers,
    )

    missing_reason = await test_client.post(
        f"/api/v1/violations/{violation.id}/reopen", json={}, headers=headers
    )
    assert missing_reason.status_code == 422

    reopened = await test_client.post(
        f"/api/v1/violations/{violation.id}/reopen",
        json={"reason": "The same worker was seen without a helmet ten minutes later"},
        headers=headers,
    )
    assert reopened.status_code == 200, reopened.text
    body = reopened.json()
    assert body["status"] == "open"
    assert body["resolved_at"] is None

    await db_session.refresh(violation)
    assert violation.closure_history[0]["action_taken"] == "Helmet handed out"
    assert violation.closure_history[0]["closure_evidence"] == "Photo 12"
    # The original actor and time are the point of keeping the closure, not just its words.
    assert violation.closure_history[0]["closed_by"] == supervisor.id
    assert violation.closure_history[0]["resolved_at"] is not None
    assert violation.reopen_reason.startswith("The same worker")

    audit = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "violation.reopened")))
        .scalars()
        .all()
    )
    assert len(audit) == 1
    assert audit[0].details["reason"].startswith("The same worker")
    assert audit[0].details["before"]["status"] == "closed"
    assert audit[0].details["after"]["status"] == "open"


async def test_the_reopen_is_on_the_response_the_console_reads(test_client, db_session):
    """A reopened row has to say it was reopened, and by whom.

    The columns existed and the reopen route wrote them, but ``ViolationResponse`` did not carry
    them: the row went back into the queue looking exactly like one nobody had touched, and the
    only proof of the reopen was in the audit trail.
    """
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-reopen-response", "site_supervisor", site.id)
    headers = await auth_headers(db_session, supervisor)
    await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "Helmet handed out", "evidence": "Photo 12"},
        headers=headers,
    )

    reopened = await test_client.post(
        f"/api/v1/violations/{violation.id}/reopen",
        json={"reason": "The same worker was seen without a helmet ten minutes later"},
        headers=headers,
    )
    assert reopened.status_code == 200, reopened.text
    body = reopened.json()
    assert body["status"] == "open"
    assert body["reopened_by"] == supervisor.id
    assert body["reopened_by_name"] == "sup-reopen-response"
    assert body["reopened_at"] is not None
    assert body["reopen_reason"].startswith("The same worker")
    # The closure it lifted travels with the row instead of being erased.
    assert body["closure_history"][0]["action_taken"] == "Helmet handed out"
    assert body["closure_history"][0]["closure_evidence"] == "Photo 12"
    assert body["closure_history"][0]["closed_by"] == supervisor.id

    # And the list the console renders carries them too, not only the write's own answer.
    listed = await test_client.get("/api/v1/violations", headers=headers)
    row = next(item for item in listed.json()["items"] if item["id"] == violation.id)
    assert row["reopened_by_name"] == "sup-reopen-response"
    assert row["reopen_reason"].startswith("The same worker")
    assert row["closure_history"][0]["action_taken"] == "Helmet handed out"


async def test_a_reopen_reason_of_spaces_is_refused_like_a_closure_of_spaces(
    test_client, db_session
):
    """The field's minimum length counts characters; three spaces are three characters.

    The closure's action already refuses that; the reopen's reason did not, so a row could go
    back into the queue with a reason that says nothing.
    """
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-reopen-blank", "site_supervisor", site.id)
    headers = await auth_headers(db_session, supervisor)
    await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "Helmet handed out"},
        headers=headers,
    )

    blank = await test_client.post(
        f"/api/v1/violations/{violation.id}/reopen", json={"reason": "   "}, headers=headers
    )
    assert blank.status_code == 422

    padded = await test_client.post(
        f"/api/v1/violations/{violation.id}/reopen",
        json={"reason": "  seen again ten minutes later  "},
        headers=headers,
    )
    assert padded.status_code == 200, padded.text
    await db_session.refresh(violation)
    assert violation.reopen_reason == "seen again ten minutes later"


async def test_reopening_clears_the_escalation_so_the_row_can_climb_again(
    test_client, db_session
):
    """The sweep only takes rows whose `escalated_at` is null.

    A reopened row that kept its escalation would sit past its due time for ever without ever
    being escalated again: the ownership move would be a one-way door.
    """
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-reopen-escalated", "site_supervisor", site.id)
    violation.escalated_at = datetime(2026, 12, 25, 6, 0, 0)
    violation.escalated_to_role = "hse_officer"
    await db_session.commit()

    headers = await auth_headers(db_session, supervisor)
    await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "Helmet handed out"},
        headers=headers,
    )
    reopened = await test_client.post(
        f"/api/v1/violations/{violation.id}/reopen",
        json={"reason": "The worker was seen again without a helmet"},
        headers=headers,
    )
    assert reopened.status_code == 200, reopened.text

    await db_session.refresh(violation)
    assert violation.escalated_at is None
    assert violation.escalated_to_role is None
    assert reopened.json()["escalated_at"] is None


async def test_reopening_requires_the_authority_to_close(test_client, db_session):
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-reopen-owner", "site_supervisor", site.id)
    viewer = await _account(db_session, "viewer-reopen", "viewer", site.id)
    await test_client.post(
        f"/api/v1/violations/{violation.id}/close",
        json={"action": "Helmet handed out"},
        headers=await auth_headers(db_session, supervisor),
    )

    refused = await test_client.post(
        f"/api/v1/violations/{violation.id}/reopen",
        json={"reason": "I want it back in the queue"},
        headers=await auth_headers(db_session, viewer),
    )
    assert refused.status_code == 403


async def test_reopening_an_open_violation_is_a_conflict(test_client, db_session):
    site = await _site(db_session)
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    supervisor = await _account(db_session, "sup-reopen-open", "site_supervisor", site.id)
    response = await test_client.post(
        f"/api/v1/violations/{violation.id}/reopen",
        json={"reason": "It was never closed"},
        headers=await auth_headers(db_session, supervisor),
    )
    assert response.status_code == 409


# --- 8. two acknowledgements at the same instant -----------------------------------------


async def test_two_supervisors_acknowledging_at_once_leave_one_owner(
    test_client, db_session, monkeypatch
):
    """The second acknowledgement is refused, not a last-writer-wins overwrite.

    SQLite serialises writers by itself, so this is a PostgreSQL test: the row lock is the
    promise, and only a database that has row locks can keep it.
    """

    import pytest
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.db.session import get_db
    from tests.conftest import CSRF_HEADERS, CSRF_TOKEN, TEST_DATABASE_URL

    if not TEST_DATABASE_URL.startswith("postgresql"):
        pytest.skip("row-lock concurrency is a PostgreSQL guarantee")

    site = await _site(db_session)
    camera = await _camera(db_session, site)
    violation = await _violation(db_session, camera)
    first = await _account(db_session, "sup-race-a", "site_supervisor", site.id)
    second = await _account(db_session, "sup-race-b", "site_supervisor", site.id)
    first_headers = {**CSRF_HEADERS, **await auth_headers(db_session, first)}
    second_headers = {**CSRF_HEADERS, **await auth_headers(db_session, second)}

    from app.main import create_app

    engine = create_async_engine(TEST_DATABASE_URL, future=True)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    app = create_app()

    async def override_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    async with (
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=first_headers,
            cookies={"csrf_token": CSRF_TOKEN},
        ) as one,
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=second_headers,
            cookies={"csrf_token": CSRF_TOKEN},
        ) as two,
    ):
        responses = await asyncio.gather(
            one.post(f"/api/v1/violations/{violation.id}/acknowledge"),
            two.post(f"/api/v1/violations/{violation.id}/acknowledge"),
        )
    await engine.dispose()

    assert sorted(response.status_code for response in responses) == [200, 409]
    await db_session.refresh(violation)
    assert violation.acknowledged_by in {first.id, second.id}
    rows = (
        (
            await db_session.execute(
                select(AuditLog).where(AuditLog.action == "violation.acknowledged")
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
