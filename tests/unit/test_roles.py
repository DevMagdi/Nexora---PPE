"""The role matrix: what each job may do, and the one rule the database cannot hold."""

from __future__ import annotations

import pytest

from app.core import roles


def test_the_matrix_matches_the_jobs_it_is_named_after():
    assert roles.ROLES == (
        "admin",
        "supervisor",
        "hse",
        "site_manager",
        "contractor",
        "viewer",
    )
    # The administrator runs the installation.
    assert roles.capabilities(roles.ADMIN) == sorted(roles.CAPABILITIES[roles.ADMIN])
    assert roles.can(roles.ADMIN, roles.MANAGE_USERS)
    # The HSE officer owns the record but changes no equipment.
    assert roles.can(roles.HSE, roles.VIEW_REPORTS)
    assert roles.can(roles.HSE, roles.RESOLVE_VIOLATIONS)
    assert not roles.can(roles.HSE, roles.MANAGE_CAMERAS)
    assert not roles.can(roles.HSE, roles.MANAGE_USERS)
    # The plant manager answers for the site and does not operate it.
    assert roles.can(roles.SITE_MANAGER, roles.VIEW_ALERT_FAILURES)
    assert not roles.can(roles.SITE_MANAGER, roles.RESOLVE_VIOLATIONS)
    # A contractor sees the record of the area they work in and nothing else.
    assert roles.capabilities(roles.CONTRACTOR) == [roles.VIEW_VIOLATIONS]
    # Nobody unknown gets anything by accident.
    assert not roles.can("someone_new", roles.VIEW_VIOLATIONS)


def test_a_contractor_must_be_confined_to_a_site():
    assert roles.requires_site(roles.CONTRACTOR)
    assert not roles.requires_site(roles.SUPERVISOR)
    assert not roles.requires_site(roles.VIEWER)


def test_every_role_has_a_label_a_person_recognises():
    assert set(roles.ROLE_LABELS) == set(roles.ROLES)
    assert all(roles.ROLE_LABELS[role].strip() for role in roles.ROLES)


@pytest.mark.anyio
async def test_a_contractor_account_without_a_site_is_refused(test_client, db_session) -> None:
    from app.db.models import Site

    site = Site(name="مصنع", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)

    refused = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "contractor1", "role": "contractor"},
    )
    assert refused.status_code == 422
    assert "confined" in refused.text

    created = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "contractor1", "role": "contractor", "site_id": site.id},
    )
    assert created.status_code in (200, 201), created.text
    assert created.json()["role"] == "contractor"
    assert created.json()["site_id"] == site.id


@pytest.mark.anyio
async def test_an_hse_account_reads_reports_but_cannot_create_a_camera(
    test_client, db_session
) -> None:
    from app.core.auth import create_access_token
    from app.db.models import Site, User

    site = Site(name="مصنع", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    hse = User(
        username="hse1",
        password_hash="x",
        role="hse",
        is_active=True,
        must_change_password=False,
        site_id=site.id,
    )
    db_session.add(hse)
    await db_session.commit()
    await db_session.refresh(hse)
    headers = {
        "Authorization": f"Bearer {create_access_token(str(hse.id), token_version=hse.token_version)}"
    }

    report = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-17&shift=morning", headers=headers
    )
    assert report.status_code == 200, report.text

    camera = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "CAM-X",
            "source_type": "file",
            "source_uri": "/downloads/real-input/site-only.mp4",
            "enabled_classes": ["NO-Hardhat"],
        },
        headers=headers,
    )
    assert camera.status_code == 403
