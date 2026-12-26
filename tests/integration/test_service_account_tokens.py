"""A service account token can be minted, authenticates, and dies when revoked or expired.

The audit that prompted this file: the verification path existed and was sound, but nothing in
the repository created a ``ServiceAccountToken`` row - no route, no CLI, no script - while
``manage_service_tokens`` was published as a capability.
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

from sqlalchemy import select

from app.core.auth import hash_password
from app.db.models import ServiceAccountToken, Site, User, utc_now


async def _service_account(db) -> User:
    site = Site(name="Token plant", kind="factory", location="Industrial zone")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    account = User(
        username="etl.service",
        role="service_account",
        site_id=site.id,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db.add(account)
    await db.commit()
    await db.refresh(account)
    return account


async def _mint(test_client, account: User) -> str:
    response = await test_client.post(
        "/api/v1/auth/service-tokens",
        json={
            "username": account.username,
            "label": "ETL integration",
            "capabilities": ["view_violations"],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["token"]


async def test_a_minted_token_authenticates_and_a_revoked_or_expired_one_does_not(
    test_client, db_session
):
    account = await _service_account(db_session)
    raw = await _mint(test_client, account)

    accepted = await test_client.get(
        "/api/v1/violations", headers={"Authorization": f"Bearer {raw}"}
    )
    assert accepted.status_code == 200, accepted.text

    row = (
        await db_session.execute(
            select(ServiceAccountToken).where(
                ServiceAccountToken.token_hash == hashlib.sha256(raw.encode("utf-8")).hexdigest()
            )
        )
    ).scalar_one()
    assert json.loads(row.capabilities) == ["view_violations"]
    await db_session.refresh(row)
    # The touch is committed on its own short session; without that it was rolled back with
    # the read and the column stayed null.
    assert row.last_used_at is not None

    row.revoked_at = utc_now()
    await db_session.commit()
    revoked = await test_client.get(
        "/api/v1/violations", headers={"Authorization": f"Bearer {raw}"}
    )
    assert revoked.status_code == 401

    second = await _mint(test_client, account)
    second_row = (
        await db_session.execute(
            select(ServiceAccountToken).where(
                ServiceAccountToken.token_hash == hashlib.sha256(second.encode("utf-8")).hexdigest()
            )
        )
    ).scalar_one()
    second_row.expires_at = utc_now() - timedelta(minutes=1)
    await db_session.commit()
    expired = await test_client.get(
        "/api/v1/violations", headers={"Authorization": f"Bearer {second}"}
    )
    assert expired.status_code == 401


async def test_a_token_cannot_be_issued_a_capability_its_role_does_not_hold(
    test_client, db_session
):
    """The published table says a service account holds view_violations; the route agrees."""
    account = await _service_account(db_session)
    response = await test_client.post(
        "/api/v1/auth/service-tokens",
        json={
            "username": account.username,
            "label": "Reports only",
            "capabilities": ["view_reports"],
        },
    )
    assert response.status_code == 422, response.text
    assert "view_reports" in response.json()["detail"]


async def test_a_token_cannot_use_a_capability_it_was_not_issued_for(test_client, db_session):
    account = await _service_account(db_session)
    response = await test_client.post(
        "/api/v1/auth/service-tokens",
        json={
            "username": account.username,
            "label": "Violations only",
            "capabilities": ["view_violations"],
        },
    )
    assert response.status_code == 201
    raw = response.json()["token"]

    refused = await test_client.get(
        "/api/v1/reports/shift?site_id=1&day=2026-12-01",
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert refused.status_code == 403
