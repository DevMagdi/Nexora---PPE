"""The dashboard's site count obeys the portfolio scope the rest of the numbers obey."""

from __future__ import annotations

from app.core.auth import hash_password
from app.db.models import Site, User
from tests.support import auth_headers


async def _site(db, name: str, portfolio: str) -> Site:
    site = Site(name=name, kind="factory", location="Industrial zone", portfolio=portfolio)
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def test_a_portfolio_owner_counts_only_its_own_sites(test_client, db_session):
    await _site(db_session, "North 1", "north")
    await _site(db_session, "North 2", "north")
    await _site(db_session, "South 1", "south")
    owner = User(
        username="dashboard-portfolio",
        role="portfolio_owner",
        portfolio="north",
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db_session.add(owner)
    await db_session.commit()
    await db_session.refresh(owner)

    response = await test_client.get(
        "/api/v1/dashboard", headers=await auth_headers(db_session, owner)
    )
    assert response.status_code == 200, response.text
    assert response.json()["sites"] == 2
