"""The permission rules, each proved on its own against the running application.

Rule 1 (scope before role), rule 2 (seniority), rule 5 (a viewer sees live and nothing else),
rule 7 (a contractor's account ends), rule 9 (a service account is a token, not a login) and
rule 12 (the table the console reads).
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

from app.core.auth import hash_password
from app.db.models import ServiceAccountToken, User
from tests.support import session_token


async def _account(db, name: str, role: str, *, site_id=None, zone=None, expires_at=None) -> User:
    user = User(
        username=name,
        role=role,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
        site_id=site_id,
        zone=zone,
        access_expires_at=expires_at,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _site(db, name: str):
    from app.db.models import Site

    site = Site(name=name, kind="factory")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


def _headers(token: str) -> dict:
    from tests.conftest import CSRF_HEADERS

    return {"Authorization": f"Bearer {token}", **CSRF_HEADERS}


async def test_rule_1_a_role_that_needs_a_site_is_refused_without_one(test_client, db_session):
    site_admin = await _account(db_session, "no-site-admin", "site_admin", site_id=None)
    token = await session_token(db_session, site_admin)

    response = await test_client.get("/api/v1/violations/export", headers=_headers(token))

    assert response.status_code == 403
    assert "no site scope" in response.json()["detail"]


async def test_rule_1_a_role_that_needs_a_zone_is_refused_without_one(test_client, db_session):
    site = await _site(db_session, "Zone plant")
    officer = await _account(
        db_session, "no-zone-officer", "hse_officer", site_id=site.id, zone=None
    )
    token = await session_token(db_session, officer)

    response = await test_client.post(
        "/api/v1/violations/1/resolve",
        json={"action": "تم إبلاغ المشرف"},
        headers=_headers(token),
    )

    assert response.status_code == 403
    assert "no zone scope" in response.json()["detail"]


async def test_rule_2_a_site_admin_cannot_mint_a_platform_admin(test_client, db_session):
    site = await _site(db_session, "Escalation plant")
    site_admin = await _account(db_session, "site-admin-esc", "site_admin", site_id=site.id)
    token = await session_token(db_session, site_admin)

    response = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "sneaky", "role": "platform_admin", "site_id": None},
        headers=_headers(token),
    )

    assert response.status_code == 403, response.text
    assert "cannot create or change" in response.json()["detail"]


async def test_rule_2_a_site_admin_may_still_create_below_itself(test_client, db_session):
    site = await _site(db_session, "Hiring plant")
    site_admin = await _account(db_session, "site-admin-hire", "site_admin", site_id=site.id)
    token = await session_token(db_session, site_admin)

    response = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "new-viewer", "role": "viewer", "site_id": site.id},
        headers=_headers(token),
    )

    assert response.status_code == 201, response.text


async def test_rule_5_a_viewer_cannot_export(test_client, db_session):
    site = await _site(db_session, "Viewer plant")
    viewer = await _account(db_session, "live-only", "viewer", site_id=site.id)
    token = await session_token(db_session, viewer)

    response = await test_client.get("/api/v1/violations/export", headers=_headers(token))

    assert response.status_code == 403
    assert response.json()["detail"] == "Insufficient permissions"


async def test_rule_7_an_expired_contractor_is_refused_on_the_next_request(test_client, db_session):
    site = await _site(db_session, "Contractor plant")
    contractor = await _account(
        db_session,
        "left-the-site",
        "contractor_user",
        site_id=site.id,
        zone="خط التعبئة",
        expires_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1),
    )
    token = await session_token(db_session, contractor)

    response = await test_client.get("/api/v1/violations", headers=_headers(token))

    assert response.status_code == 401
    assert response.json()["detail"] == "This account has expired"


async def test_rule_9_a_service_account_cannot_sign_in(test_client, db_session):
    await _account(db_session, "robot", "service_account")

    response = await test_client.post(
        "/api/v1/auth/login", data={"username": "robot", "password": "StrongPass!2026-Local"}
    )

    assert response.status_code == 403
    assert "token" in response.json()["detail"]


async def test_rule_9_a_service_token_uses_only_what_it_was_issued_for(test_client, db_session):
    site = await _site(db_session, "Robot plant")
    robot = await _account(db_session, "robot-2", "service_account", site_id=site.id)
    read_token = "nxs_" + "a" * 40
    narrow_token = "nxs_" + "c" * 40
    for raw, capabilities in ((read_token, ["view_violations"]), (narrow_token, [])):
        db_session.add(
            ServiceAccountToken(
                user_id=robot.id,
                label="reporting",
                token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                capabilities=json.dumps(capabilities),
                created_at=datetime.now(UTC).replace(tzinfo=None),
            )
        )
    await db_session.commit()

    listing = await test_client.get("/api/v1/violations", headers=_headers(read_token))
    # The role is the ceiling: a token can never do more than its account's role allows.
    exporting = await test_client.get("/api/v1/violations/export", headers=_headers(read_token))
    # And the token is a second ceiling: an empty capability list can read nothing.
    narrowed = await test_client.get("/api/v1/violations", headers=_headers(narrow_token))

    assert listing.status_code == 200
    assert exporting.status_code == 403
    assert exporting.json()["detail"] == "Insufficient permissions"
    assert narrowed.status_code == 403
    assert "not issued for that action" in narrowed.json()["detail"]


async def test_rule_9_a_revoked_token_stops_working(test_client, db_session):
    site = await _site(db_session, "Revoked plant")
    robot = await _account(db_session, "robot-3", "service_account", site_id=site.id)
    raw = "nxs_" + "b" * 40
    row = ServiceAccountToken(
        user_id=robot.id,
        label="reporting",
        token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        capabilities=json.dumps(["view_violations"]),
        created_at=datetime.now(UTC).replace(tzinfo=None),
    )
    db_session.add(row)
    await db_session.commit()

    assert (await test_client.get("/api/v1/violations", headers=_headers(raw))).status_code == 200

    row.revoked_at = datetime.now(UTC).replace(tzinfo=None)
    await db_session.commit()

    assert (await test_client.get("/api/v1/violations", headers=_headers(raw))).status_code == 401


async def test_rule_12_the_table_is_published_for_the_console(test_client):
    response = await test_client.get("/api/v1/meta/permissions")

    assert response.status_code == 200
    table = response.json()
    assert len(table["roles"]) == 11
    scopes = {row["role"]: row["scope"] for row in table["roles"]}
    assert scopes["hse_officer"] == "site_zone"
    assert scopes["platform_admin"] == "global"
    viewer = next(row for row in table["roles"] if row["role"] == "viewer")
    assert viewer["capabilities"] == ["view_live"]
    assert set(table["dual_control_actions"]) == {
        "detection_rule.change",
        "retention.delete_or_shorten",
        "export.bulk",
    }


async def test_rule_12_the_console_catalogue_comes_from_the_table(test_client):
    """The users screen renders this: no role is offered that the server would refuse."""
    response = await test_client.get("/api/v1/auth/roles")

    assert response.status_code == 200
    roles = response.json()["roles"]
    assert {row["key"] for row in roles} == {
        "platform_admin",
        "site_admin",
        "hse_manager",
        "hse_officer",
        "site_supervisor",
        "viewer",
        "auditor",
        "portfolio_owner",
        "contractor_admin",
        "contractor_user",
        "service_account",
    }
    platform = next(row for row in roles if row["key"] == "platform_admin")
    # Provisioning a platform administrator is the CLI's job; no screen may offer it.
    assert platform["assignable"] is False
    # Every role carries the level the screens compare, so no screen needs a role's name.
    assert all(isinstance(row["level"], int) and row["level"] > 0 for row in roles)


async def test_rule_2_the_users_payload_carries_the_level_the_screen_compares(
    test_client, db_session
):
    await _account(db_session, "level-viewer", "viewer", site_id=None)

    listing = await test_client.get("/api/v1/auth/users")

    assert listing.status_code == 200
    rows = {row["username"]: row for row in listing.json()}
    assert rows["level-viewer"]["level"] == 20
    assert rows["admin"]["level"] == 100
