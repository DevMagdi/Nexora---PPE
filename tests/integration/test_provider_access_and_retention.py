"""Rule 10 (the provider sees nothing until the client says so) and rule 11 (retention).

Both are about the two things a client is most exposed by: someone outside the plant watching
their cameras, and the record of an accident disappearing. Neither is a setting one person can
change alone.
"""

from __future__ import annotations

from sqlalchemy import select

from app.core.auth import hash_password
from app.db.models import AuditLog, User
from tests.conftest import CSRF_HEADERS
from tests.support import session_token


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", **CSRF_HEADERS}


async def _account(db, name: str, role: str, site_id=None) -> User:
    user = User(
        username=name,
        role=role,
        site_id=site_id,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _actions(db) -> list[str]:
    return list((await db.execute(select(AuditLog.action))).scalars().all())


async def test_rule_10_there_is_no_video_access_without_a_grant(test_client, db_session):
    response = await test_client.post("/api/v1/provider-access/sessions?grant_id=999")

    assert response.status_code == 403
    assert "closed" in response.json()["detail"]
    assert "provider_access.denied" in await _actions(db_session)


async def test_rule_10_only_an_account_that_may_grant_can_grant(test_client, db_session):
    from app.db.models import Site

    site = Site(name="Grant plant", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    site_admin = await _account(db_session, "grant-site-admin", "site_admin", site.id)
    token = await session_token(db_session, site_admin)

    response = await test_client.post(
        "/api/v1/provider-access/grants",
        json={"reason": "remote support for the gate camera", "hours": 2},
        headers=_headers(token),
    )

    assert response.status_code == 403


async def test_rule_10_a_grant_opens_a_session_for_a_while_and_then_stops(test_client, db_session):
    created = await test_client.post(
        "/api/v1/provider-access/grants",
        json={"reason": "remote support for the gate camera", "hours": 1},
    )
    assert created.status_code == 201, created.text
    grant_id = created.json()["id"]

    opened = await test_client.post(f"/api/v1/provider-access/sessions?grant_id={grant_id}")
    assert opened.status_code == 200
    assert opened.json()["active"] is True

    revoked = await test_client.delete(f"/api/v1/provider-access/grants/{grant_id}")
    assert revoked.status_code == 204

    after = await test_client.post(f"/api/v1/provider-access/sessions?grant_id={grant_id}")
    assert after.status_code == 403

    actions = await _actions(db_session)
    assert "provider_access.granted" in actions
    assert "provider_access.session_opened" in actions
    assert "provider_access.revoked" in actions


async def test_rule_10_a_grant_cannot_be_longer_than_a_working_day(test_client):
    response = await test_client.post(
        "/api/v1/provider-access/grants",
        json={"reason": "remote support for the gate camera", "hours": 24},
    )

    assert response.status_code == 422


async def test_rule_11_the_installation_defaults_are_three_and_seven_years(test_client):
    response = await test_client.get("/api/v1/retention")

    assert response.status_code == 200
    body = response.json()
    assert body["evidence_days"] == 1095
    assert body["evidence_locked_days"] == 2555
    assert body["source"] == "installation default"


async def test_rule_11_lengthening_needs_no_second_person(test_client):
    response = await test_client.put(
        "/api/v1/retention",
        json={"evidence_days": 1200, "violations_days": 1200, "evidence_locked_days": 2600},
    )

    assert response.status_code == 200
    assert response.json()["evidence_days"] == 1200


async def test_rule_11_shortening_needs_a_second_person(test_client, db_session):
    refused = await test_client.put(
        "/api/v1/retention",
        json={"evidence_days": 90, "violations_days": 90, "evidence_locked_days": 90},
    )
    assert refused.status_code == 409
    assert "second person" in refused.json()["detail"]

    requested = await test_client.post(
        "/api/v1/retention/approvals",
        json={
            "evidence_days": 90,
            "violations_days": 90,
            "evidence_locked_days": 90,
            "reason": "the client asked for a shorter period in writing",
        },
    )
    assert requested.status_code == 201
    approval_id = requested.json()["approval_id"]

    # The same account cannot approve its own request.
    self_approval = await test_client.post(f"/api/v1/retention/approvals/{approval_id}/approve")
    assert self_approval.status_code == 403

    approver = await _account(db_session, "second-admin", "platform_admin")
    token = await session_token(db_session, approver)
    approved = await test_client.post(
        f"/api/v1/retention/approvals/{approval_id}/approve", headers=_headers(token)
    )
    assert approved.status_code == 200

    applied = await test_client.put(
        "/api/v1/retention",
        json={
            "evidence_days": 90,
            "violations_days": 90,
            "evidence_locked_days": 90,
            "approval_id": approval_id,
        },
    )
    assert applied.status_code == 200
    assert applied.json()["evidence_days"] == 90
    assert "retention.changed" in await _actions(db_session)
