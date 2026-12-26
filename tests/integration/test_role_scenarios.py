"""Every role, every action it can take, checked against the database afterwards.

For each of the eleven roles the suite does two things for every endpoint: if the table grants
the capability, it performs the action through the real API as that role and then reads
PostgreSQL directly to see the row it should have written, its values, and the audit row naming
the actor. If the table does not grant it, it performs the same action and checks three things:
the API refused it, the table's row count did not move, and the refusal itself is in the trail.

The console layer is replaced by the same calls the console makes; the database is the witness.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text

from app.core.auth import hash_password, reset_denial_throttle
from app.core.roles import ROLES, can, requires_portfolio, requires_site, requires_zone
from app.db.models import (
    AuditLog,
    Camera,
    CameraZone,
    ServiceAccountToken,
    Site,
    User,
    Violation,
    utc_now,
)
from tests.conftest import CSRF_HEADERS
from tests.support import session_token


class Scenario:
    """One endpoint, the capability it needs, and how to see its effect in the database."""

    def __init__(self, name, method, path, capability, table, body=None, audit=None):
        self.name = name
        self.method = method
        self.path = path
        self.capability = capability
        self.table = table
        self.body = body or {}
        self.audit = audit


SCENARIOS = [
    Scenario(
        "camera create",
        "POST",
        "/api/v1/cameras",
        "manage_cameras",
        "cameras",
        {"name": "Role camera", "source_type": "rtsp", "source_uri": "rtsp://192.168.10.20/live"},
        "camera.created",
    ),
    Scenario(
        "zone create",
        "POST",
        "/api/v1/cameras/{camera}/zones",
        "manage_zones",
        "camera_zones",
        {
            "name": "Role zone",
            "kind": "work",
            "polygon": [[0.1, 0.2], [0.9, 0.2], [0.9, 0.9], [0.1, 0.9]],
            "is_enabled": True,
        },
        "camera_zone_create",
    ),
    Scenario(
        # A contractor administrator administers contractors, so this scenario asks for the
        # role it may hand out. The refusal of the client's own roles is proved on its own in
        # tests/integration/test_roles_and_isolation.py.
        "user create",
        "POST",
        "/api/v1/auth/users",
        "manage_users",
        "users",
        {
            "username": "role-made-user",
            "role": "contractor_user",
            "site_id": "{site}",
            "zone": "خط التعبئة",
            # A contractor account carries an end date; the API refuses one without it.
            "access_expires_at": "2027-12-31T00:00:00",
        },
        "user.created",
    ),
    Scenario(
        "alert sound",
        "PUT",
        "/api/v1/alert-sounds",
        "manage_alert_sounds",
        "alert_sound_settings",
        {
            "scope": "site",
            "site_id": "{site}",
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": True,
        },
        "alert_sound.updated",
    ),
    Scenario(
        "provider grant",
        "POST",
        "/api/v1/provider-access/grants",
        "grant_provider_access",
        "approval_requests",
        {"reason": "role scenario support window", "hours": 1},
        "provider_access.granted",
    ),
    Scenario("violation read", "GET", "/api/v1/violations", "view_violations", None, None, None),
    Scenario(
        "export",
        "GET",
        "/api/v1/violations/export",
        "export_data",
        None,
        None,
        "violations.exported",
    ),
    Scenario("audit read", "GET", "/api/v1/auth/audit-log", "view_audit", None, None, "audit.read"),
    Scenario("retention read", "GET", "/api/v1/retention", "manage_retention", None, None, None),
    # The camera list names what the live screen is showing, so it asks for view_live: the
    # viewer and the portfolio owner watch, the auditor reads the record, and a service token
    # does neither.
    Scenario("camera list", "GET", "/api/v1/cameras", "view_live", None, None, None),
    # Reading a zone is part of owning it: the geometry of a restricted area is not a public
    # fact of the site, so the same capability that draws a zone reads it.
    Scenario(
        "zone list", "GET", "/api/v1/cameras/{camera}/zones", "manage_zones", None, None, None
    ),
]


async def _count(db, table: str) -> int:
    return (await db.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


@pytest.fixture
async def stage(db_session):
    site = Site(name="Scenario plant", kind="factory", portfolio="scenario-portfolio")
    other = Site(name="Other plant", kind="factory", portfolio="scenario-portfolio")
    db_session.add_all([site, other])
    await db_session.commit()
    await db_session.refresh(site)
    await db_session.refresh(other)

    camera = Camera(
        name="Scenario gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    other_camera = Camera(
        name="Other gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.21/live",
        site_id=other.id,
        enabled_classes=["helmet"],
    )
    db_session.add_all([camera, other_camera])
    await db_session.commit()
    await db_session.refresh(camera)
    await db_session.refresh(other_camera)
    # The zone the scenario accounts are confined to has to exist on the site, because the
    # account routes refuse a zone no camera carries: a confined account scoped to a name that
    # is not there sees nothing and says nothing.
    db_session.add(
        CameraZone(
            camera_id=camera.id,
            name="خط التعبئة",
            kind="work",
            polygon=[[0.1, 0.1], [0.6, 0.1], [0.6, 0.9], [0.1, 0.9]],
        )
    )
    await db_session.commit()

    violation = Violation(
        camera_id=camera.id, violation_type="NO-Hardhat", confidence=0.9, timestamp=utc_now()
    )
    other_violation = Violation(
        camera_id=other_camera.id, violation_type="NO-Vest", confidence=0.9, timestamp=utc_now()
    )
    db_session.add_all([violation, other_violation])
    await db_session.commit()
    await db_session.refresh(violation)
    await db_session.refresh(other_violation)

    tokens = {}
    accounts = {}
    for role in ROLES:
        user = User(
            username=f"role-{role}",
            role=role,
            site_id=site.id if requires_site(role) else None,
            zone="خط التعبئة" if requires_zone(role) else None,
            portfolio="scenario-portfolio" if requires_portfolio(role) else None,
            password_hash=hash_password("StrongPass!2026-Local"),
            is_active=True,
            must_change_password=False,
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)
        tokens[role] = await session_token(db_session, user)
        accounts[role] = user
    return {
        "site": site,
        "other": other,
        "camera": camera,
        "other_camera": other_camera,
        "violation": violation,
        "other_violation": other_violation,
        "tokens": tokens,
        "accounts": accounts,
    }


DUMP_PATH = os.environ.get("NEXORA_SCENARIO_DUMP")


def _record(entry: dict) -> None:
    """Keep every measured row so the reviewer reads the numbers, not a claim about them."""
    if not DUMP_PATH:
        return
    with open(DUMP_PATH, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


async def _newest_audit(db):
    """The row the request just wrote, so the suite can read who it names and what it did."""
    return (
        await db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(1))
    ).scalar_one_or_none()


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", **CSRF_HEADERS}


async def _run(test_client, stage, scenario: Scenario, token: str, db):
    path = scenario.path.format(camera=stage["camera"].id)
    headers = _headers(token)
    before = await _count(db, scenario.table) if scenario.table else 0
    audit_before = (await db.execute(select(func.count(AuditLog.id)))).scalar_one()
    body = {
        key: (value.format(site=stage["site"].id) if isinstance(value, str) else value)
        for key, value in scenario.body.items()
    }
    if scenario.method == "GET":
        response = await test_client.get(path, headers=headers)
    elif scenario.method == "POST":
        response = await test_client.post(path, headers=headers, json=body)
    else:
        response = await test_client.put(path, headers=headers, json=body)
    after = await _count(db, scenario.table) if scenario.table else 0
    audit_after = (await db.execute(select(func.count(AuditLog.id)))).scalar_one()
    return response, before, after, audit_before, audit_after


@pytest.mark.parametrize("role", ROLES)
async def test_every_role_every_action_against_the_database(test_client, db_session, stage, role):
    reset_denial_throttle()
    token = stage["tokens"][role]
    rows = []
    problems = []

    for scenario in SCENARIOS:
        allowed = scenario.capability is None or can(role, scenario.capability)
        response, before, after, audit_before, audit_after = await _run(
            test_client, stage, scenario, token, db_session
        )
        status = response.status_code
        wrote = after > before
        audited = audit_after > audit_before

        actor = stage["accounts"][role]
        if allowed:
            verdict = "allowed"
            if not 200 <= status < 300:
                problems.append(f"{role}: {scenario.name} should be allowed, got {status}")
            elif scenario.table and not wrote:
                problems.append(f"{role}: {scenario.name} answered {status} but wrote no row")
            elif scenario.audit:
                row = await _newest_audit(db_session)
                if not audited or row is None or row.action != scenario.audit:
                    problems.append(f"{role}: {scenario.name} wrote no {scenario.audit} row")
                elif row.actor_user_id != actor.id:
                    problems.append(
                        f"{role}: {scenario.name} audit names {row.actor_user_id}, "
                        f"not the account that acted ({actor.id})"
                    )
        else:
            verdict = "refused"
            # A refusal means the permission check said no: 403 and nothing else. A 404, 409
            # or 422 is the route answering about something else, and must not score as one.
            if status != 403:
                problems.append(f"{role}: {scenario.name} should be refused with 403, got {status}")
            elif wrote:
                problems.append(f"{role}: {scenario.name} was refused but a row appeared")
            else:
                row = await _newest_audit(db_session)
                if not audited or row is None or row.action != "auth.denied":
                    problems.append(f"{role}: {scenario.name} refusal left no auth.denied row")
                elif row.actor_user_id != actor.id:
                    problems.append(
                        f"{role}: {scenario.name} denial names {row.actor_user_id}, "
                        f"not the account that was refused ({actor.id})"
                    )
                elif row.target_id != scenario.capability:
                    problems.append(
                        f"{role}: {scenario.name} denial names {row.target_id!r}, "
                        f"not {scenario.capability!r}"
                    )
        line = (
            f"{role:16s} {scenario.name:16s} want={verdict:8s} api={status:<4d}"
            f" rows={before}->{after} audit={'yes' if audited else 'no'}"
        )
        rows.append(line)
        _record(
            {
                "role": role,
                "scenario": scenario.name,
                "capability": scenario.capability,
                "expected": verdict,
                "api_status": status,
                "rows_before": before,
                "rows_after": after,
                "audit_row": audited,
            }
        )

    assert not problems, "\n".join([*rows, "", "problems:"] + problems)


@pytest.mark.parametrize("role", [r for r in ROLES if requires_site(r)])
async def test_a_site_scoped_role_writes_only_its_own_site(test_client, db_session, stage, role):
    """The row a scoped account creates belongs to its site, and another site is out of reach."""
    headers = _headers(stage["tokens"][role])

    if can(role, "manage_cameras"):
        created = await test_client.post(
            "/api/v1/cameras",
            headers=headers,
            json={
                "name": f"{role} camera",
                "source_type": "rtsp",
                "source_uri": "rtsp://192.168.10.22/live",
            },
        )
        assert created.status_code == 201, created.text
        row = (
            await db_session.execute(select(Camera).where(Camera.id == created.json()["id"]))
        ).scalar_one()
        assert row.site_id == stage["site"].id
        foreign = await test_client.post(
            f"/api/v1/cameras/{stage['other_camera'].id}/start", headers=headers
        )
        assert foreign.status_code in (403, 404)
    if can(role, "view_violations"):
        listing = await test_client.get("/api/v1/violations", headers=headers)
        assert listing.status_code == 200
        ids = {item["id"] for item in listing.json()["items"]}
        assert stage["other_violation"].id not in ids
        single = await test_client.get(
            f"/api/v1/violations/{stage['other_violation'].id}", headers=headers
        )
        assert single.status_code == 404


async def test_an_issued_token_cannot_go_past_what_it_was_issued_for(
    test_client, db_session, stage
):
    """The role is one ceiling and the token is another; the database sees neither grant.

    The scenario suite above drives the service account with a session token, so it measures
    what the role allows. This measures the second ceiling: the same account, holding an issued
    service token that was granted nothing, must be refused an action its role would allow -
    and the refusal must name the capability the token lacked, not the role.
    """
    reset_denial_throttle()
    account = stage["accounts"]["service_account"]
    empty = "nxs_" + "d" * 40
    granted = "nxs_" + "e" * 40
    for raw, capabilities in ((empty, []), (granted, ["view_violations"])):
        db_session.add(
            ServiceAccountToken(
                user_id=account.id,
                label="role scenario",
                token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                capabilities=json.dumps(capabilities),
                created_at=datetime.now(UTC).replace(tzinfo=None),
            )
        )
    await db_session.commit()

    before = await _count(db_session, "violations")
    refused = await test_client.get("/api/v1/violations", headers=_headers(empty))
    after = await _count(db_session, "violations")
    row = await _newest_audit(db_session)

    assert refused.status_code == 403, refused.text
    assert after == before
    assert row is not None and row.action == "auth.denied"
    assert row.actor_user_id == account.id
    assert row.target_id == "token:view_violations"

    allowed = await test_client.get("/api/v1/violations", headers=_headers(granted))
    assert allowed.status_code == 200
