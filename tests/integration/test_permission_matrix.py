"""Every role against every endpoint, as one table.

The matrix is written from the specification, not from the routes: each endpoint declares the
capability the product says it needs, and each role's answer is worked out from the permission
table plus its scope. A row that disagrees is either a route asking the wrong question or a
table that says something the product does not mean, and both are worth failing on.
"""

from __future__ import annotations

import pytest

from app.core.auth import hash_password
from app.core.roles import ROLES, can, requires_portfolio, requires_site, requires_zone
from app.db.models import Camera, Site, User, Violation, utc_now
from tests.conftest import CSRF_HEADERS
from tests.support import session_token

# (name, method, path, capability or None for "signed in is enough")
ENDPOINTS: list[tuple[str, str, str, str | None]] = [
    ("violations", "GET", "/api/v1/violations", "view_violations"),
    ("export", "GET", "/api/v1/violations/export", "export_data"),
    (
        "shift report",
        "GET",
        "/api/v1/reports/shift?day=2026-12-24&shift=morning&site_id={site}",
        "view_reports",
    ),
    ("dashboard", "GET", "/api/v1/dashboard", "view_violations"),
    ("camera list", "GET", "/api/v1/cameras", "view_live"),
    ("camera create", "POST", "/api/v1/cameras", "manage_cameras"),
    ("site list", "GET", "/api/v1/sites", None),
    ("users", "GET", "/api/v1/auth/users", "manage_users"),
    ("audit log", "GET", "/api/v1/auth/audit-log", "view_audit"),
    ("permissions", "GET", "/api/v1/meta/permissions", None),
    ("retention", "GET", "/api/v1/retention", "manage_retention"),
    ("provider grant", "POST", "/api/v1/provider-access/grants", "grant_provider_access"),
]

# A valid body per POST endpoint, so a refusal can only come from the permission table and
# not from a validation error the matrix itself caused.
BODIES = {
    "camera create": {
        "name": "Matrix camera",
        "source_type": "rtsp",
        "source_uri": "rtsp://192.168.10.20/live",
    },
    "provider grant": {"reason": "matrix run against a live installation", "hours": 1},
}


@pytest.fixture
async def matrix(db_session):
    # The site sits in the portfolio the portfolio_owner account below carries: an owner with
    # no portfolio is refused, and an owner whose portfolio holds no site reads nothing.
    site = Site(name="Matrix plant", kind="factory", portfolio="matrix-portfolio")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    camera = Camera(
        name="Matrix gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    db_session.add(
        Violation(
            camera_id=camera.id,
            violation_type="NO-Hardhat",
            confidence=0.9,
            timestamp=utc_now(),
        )
    )
    await db_session.commit()

    accounts = {}
    for role in ROLES:
        user = User(
            username=f"matrix-{role}",
            role=role,
            site_id=site.id if requires_site(role) else None,
            zone="خط التعبئة" if requires_zone(role) else None,
            portfolio="matrix-portfolio" if requires_portfolio(role) else None,
            password_hash=hash_password("StrongPass!2026-Local"),
            is_active=True,
            must_change_password=False,
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)
        accounts[role] = await session_token(db_session, user)
    return {"site": site, "accounts": accounts}


def _expected(role: str, capability: str | None) -> str:
    """What the specification says this role gets from this endpoint."""
    if capability is None:
        return "allowed"
    return "allowed" if can(role, capability) else "refused"


@pytest.mark.parametrize("role", ROLES)
async def test_every_role_against_every_endpoint(test_client, matrix, role):
    token = matrix["accounts"][role]
    headers = {"Authorization": f"Bearer {token}", **CSRF_HEADERS}
    rows = []
    failures = []

    site_id = matrix["site"].id
    for name, method, path, capability in ENDPOINTS:
        path = path.format(site=site_id)
        if method == "GET":
            response = await test_client.get(path, headers=headers)
        else:
            response = await test_client.post(path, headers=headers, json=BODIES[name])
        got = "allowed" if 200 <= response.status_code < 300 else "refused"
        want = _expected(role, capability)
        rows.append(f"{role:16s} {name:16s} want={want:8s} got={got:8s} {response.status_code}")
        if got != want:
            failures.append(rows[-1])

    assert not failures, "\n".join(["matrix disagreements:"] + failures)
