"""The role matrix: what each job may do, and the one rule the database cannot hold."""

from __future__ import annotations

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


async def test_a_confined_account_is_not_told_about_other_plants(test_client, db_session) -> None:
    """The site picker is a list of names, and a name is information."""
    from app.core.auth import create_access_token
    from app.db.models import Site, User

    mine = Site(name="مصنعي", kind="factory")
    other = Site(name="مصنع آخر", kind="factory")
    db_session.add_all([mine, other])
    await db_session.commit()
    await db_session.refresh(mine)
    await db_session.refresh(other)

    contractor = User(
        username="contractor2",
        password_hash="x",
        role="contractor",
        is_active=True,
        must_change_password=False,
        site_id=mine.id,
    )
    db_session.add(contractor)
    await db_session.commit()
    await db_session.refresh(contractor)
    headers = {
        "Authorization": (
            f"Bearer {create_access_token(str(contractor.id), token_version=contractor.token_version)}"
        )
    }

    response = await test_client.get("/api/v1/sites", headers=headers)
    assert response.status_code == 200, response.text
    names = [row["name"] for row in response.json()]
    assert names == ["مصنعي"]

    # An unconfined account still sees both.
    everything = await test_client.get("/api/v1/sites")
    assert {row["name"] for row in everything.json()} == {"مصنعي", "مصنع آخر"}


async def test_the_server_names_every_role_and_says_which_may_be_assigned(test_client) -> None:
    """The screen carried two roles and its own Arabic while the server accepted six."""
    from app.core.roles import ROLE_LABELS, ROLES

    response = await test_client.get("/api/v1/auth/roles")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["key"] for row in body["roles"]] == list(ROLES)
    for row in body["roles"]:
        assert row["label_ar"] == ROLE_LABELS[row["key"]]
    # Provisioning an administrator is the CLI's job, so no screen offers it.
    assert [row["key"] for row in body["roles"] if row["assignable"]] == [
        role for role in ROLES if role != "admin"
    ]


async def test_the_role_catalogue_needs_a_signed_in_account(test_client) -> None:
    from app.core.auth import create_access_token

    response = await test_client.get("/api/v1/auth/roles")
    assert response.status_code == 200  # the fixture signs a user in

    anonymous = await test_client.get(
        "/api/v1/auth/roles", headers={"Authorization": "Bearer not-a-token"}
    )
    assert anonymous.status_code == 401
    assert create_access_token  # the signed-in path above used the real token


def test_the_alert_sound_write_roles_are_the_capability_holders():
    """The route used to keep a second answer to "who may write sounds" as a role literal."""
    from app.api.routes.alert_sounds import WRITE_ROLES

    derived = tuple(role for role in roles.ROLES if roles.can(role, roles.MANAGE_ALERT_SOUNDS))
    assert WRITE_ROLES == derived
    # Pinned so a change in who may write sounds is a failing test, not a surprise.
    assert set(WRITE_ROLES) == {roles.ADMIN, roles.SUPERVISOR}
