"""The users list answers with the accounts an administrator may administer.

`GET /api/v1/auth/users` returned every account on the installation, so an administrator
confined to one plant read another plant's staff: the one screen that names people, on the one
query that ignored the site boundary the rest of the product enforces. Nexora is sold per plant
and some customers run several.

The rule asserted here is the one the write paths enforced for a site administrator: an account
confined to a site administers that site and no other, so it reads that site's accounts and
nothing else; an installation-wide administrator reads them all. For the third role that holds
`manage_users`, a contractor's administrator, the write path is narrower than the site, so the
list is narrower too - the roles the catalogue lets it hand out, plus its own account. The level
rule is not a filter on the list: a peer at or above the actor's level is still its own site's
account, and hiding it would also hide the target the level rule is asserted against, so these
tests say nothing about levels.
"""

from __future__ import annotations

import pytest

from app.core.auth import hash_password
from app.db.models import Site, User
from tests.support import auth_headers


async def _site(db, name: str) -> Site:
    site = Site(name=name, kind="factory", location="Industrial zone")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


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


@pytest.fixture
async def two_plants(db_session):
    """Two plants, each with an administrator, and one administrator of the installation."""
    plant_a = await _site(db_session, "Plant A")
    plant_b = await _site(db_session, "Plant B")
    return {
        "plant_a": plant_a,
        "plant_b": plant_b,
        "admin_a": await _account(db_session, "admin.plant-a", "site_admin", plant_a.id),
        "admin_all": await _account(db_session, "admin.installation", "platform_admin"),
        "operator_a": await _account(db_session, "operator.plant-a", "viewer", plant_a.id),
        "supervisor_a": await _account(
            db_session, "supervisor.plant-a", "site_supervisor", plant_a.id
        ),
        "operator_b": await _account(db_session, "operator.plant-b", "viewer", plant_b.id),
    }


async def test_a_site_administrator_reads_only_its_own_plants_accounts(
    test_client, db_session, two_plants
):
    headers = await auth_headers(db_session, two_plants["admin_a"])

    response = await test_client.get("/api/v1/auth/users", headers=headers)

    assert response.status_code == 200, response.text
    names = {row["username"] for row in response.json()}
    # Its own plant, and every account on it. Not the other plant's operator, and not the
    # installation-wide administrator, which it could not change either.
    assert names == {"admin.plant-a", "operator.plant-a", "supervisor.plant-a"}


async def test_an_installation_wide_administrator_still_reads_every_account(
    test_client, db_session, two_plants
):
    headers = await auth_headers(db_session, two_plants["admin_all"])

    response = await test_client.get("/api/v1/auth/users", headers=headers)

    assert response.status_code == 200, response.text
    names = {row["username"] for row in response.json()}
    assert {
        "admin.plant-a",
        "operator.plant-a",
        "supervisor.plant-a",
        "operator.plant-b",
        "admin.installation",
    }.issubset(names)


async def test_a_site_administrator_can_read_its_own_account(test_client, db_session, two_plants):
    """The console renders the signed-in row from this list, so it has to contain it."""
    headers = await auth_headers(db_session, two_plants["admin_a"])

    me = await test_client.get("/api/v1/auth/me", headers=headers)
    listing = await test_client.get("/api/v1/auth/users", headers=headers)

    assert me.status_code == 200, me.text
    assert listing.status_code == 200, listing.text
    ids = {row["id"] for row in listing.json()}
    assert me.json()["id"] in ids


async def test_a_contractor_administrator_reads_only_its_contractors(
    test_client, db_session, two_plants
):
    """The third role with `manage_users` answers for its contractors, not for the client's staff.

    It is confined to the site, but its write path is narrower than the site: the catalogue lets
    it hand out contractor accounts only. So it reads those and itself, and not the plant's own
    administrator, its safety manager or another contractor's administrator - all of which the
    API refuses to change.
    """
    plant_a = two_plants["plant_a"]
    contractor_admin = await _account(
        db_session, "admin.acme", "contractor_admin", plant_a.id, "خط التعبئة"
    )
    await _account(db_session, "worker.acme", "contractor_user", plant_a.id)
    await _account(db_session, "admin.beta", "contractor_admin", plant_a.id)
    await _account(db_session, "worker.beta", "contractor_user", plant_a.id)
    headers = await auth_headers(db_session, contractor_admin)

    response = await test_client.get("/api/v1/auth/users", headers=headers)

    assert response.status_code == 200, response.text
    names = {row["username"] for row in response.json()}
    # The rule is role and site, not firm: an account carries no contractor, so the other
    # firm's worker at this plant is in the list. What is out is the client's own staff and the
    # peer administrator it cannot change.
    assert names == {"admin.acme", "worker.acme", "worker.beta"}
