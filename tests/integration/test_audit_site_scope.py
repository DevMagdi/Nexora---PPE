"""One plant's manager reads its own trail, not every plant's.

The audit that prompted this file: ``GET /auth/audit-log`` checked ``view_audit`` and applied no
site filter, so a site-1 HSE manager read the whole installation's trail.
"""

from __future__ import annotations

from app.core.auth import hash_password
from app.db.audit import add_audit_event
from app.db.models import Site, User
from tests.support import auth_headers


async def _site(db, name: str) -> Site:
    site = Site(name=name, kind="factory", location="Industrial zone")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _account(db, name: str, role: str, site_id: int | None) -> User:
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


async def test_a_site_manager_reads_only_its_site_and_the_platform_reads_both(
    test_client, db_session
):
    site_one = await _site(db_session, "Plant 1")
    site_four = await _site(db_session, "Plant 4")
    manager = await _account(db_session, "audit-site-one", "hse_manager", site_one.id)
    await add_audit_event(db_session, "test.site_one", target_type="test", site_id=site_one.id)
    await add_audit_event(db_session, "test.site_four", target_type="test", site_id=site_four.id)
    await db_session.commit()

    scoped = await test_client.get(
        "/api/v1/auth/audit-log", headers=await auth_headers(db_session, manager)
    )
    assert scoped.status_code == 200
    assert scoped.headers["X-Audit-Scope"] == "site"
    assert "installation-wide" in scoped.headers["X-Audit-Note"]
    actions = {row["action"] for row in scoped.json()}
    assert "test.site_one" in actions
    assert "test.site_four" not in actions

    # The fixture's platform administrator sees both rows.
    platform = await test_client.get("/api/v1/auth/audit-log")
    assert platform.status_code == 200
    platform_actions = {row["action"] for row in platform.json()}
    assert {"test.site_one", "test.site_four"} <= platform_actions


async def test_a_site_administrator_now_holds_the_capability_the_docstring_promised(
    test_client, db_session
):
    site = await _site(db_session, "Plant 7")
    admin = await _account(db_session, "audit-site-admin", "site_admin", site.id)
    response = await test_client.get(
        "/api/v1/auth/audit-log", headers=await auth_headers(db_session, admin)
    )
    assert response.status_code == 200, response.text


async def test_a_site_scoped_role_without_a_site_reads_nothing(test_client, db_session):
    """The filter trusts ``user.site_id`` only because a site role with no site is refused.

    If that refusal is ever relaxed, the filter would silently become a role check that reads
    the whole installation.
    """
    await _site(db_session, "Plant 9")
    manager = await _account(db_session, "audit-no-site", "hse_manager", None)
    response = await test_client.get(
        "/api/v1/auth/audit-log", headers=await auth_headers(db_session, manager)
    )
    assert response.status_code == 403
