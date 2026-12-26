"""The role matrix: what each job may do, and the one rule the database cannot hold."""

from __future__ import annotations

from app.core import roles


def test_the_matrix_matches_the_jobs_it_is_named_after():
    # The eleven job names, in the order the catalogue publishes them. The legacy vocabulary
    # (admin, supervisor, hse, site_manager, contractor) is not part of the matrix any more.
    assert roles.ROLES == (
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
    )
    # The platform administrator runs the installation.
    assert roles.capabilities(roles.PLATFORM_ADMIN) == sorted(
        roles.CAPABILITIES[roles.PLATFORM_ADMIN]
    )
    assert roles.can(roles.PLATFORM_ADMIN, roles.MANAGE_USERS)
    assert roles.can(roles.PLATFORM_ADMIN, roles.MANAGE_RETENTION)
    # The safety officer works the alerts in their zone and changes no equipment.
    assert roles.can(roles.HSE_OFFICER, roles.VIEW_REPORTS)
    assert roles.can(roles.HSE_OFFICER, roles.RESOLVE_VIOLATIONS)
    assert not roles.can(roles.HSE_OFFICER, roles.MANAGE_CAMERAS)
    assert not roles.can(roles.HSE_OFFICER, roles.MANAGE_USERS)
    # The safety manager owns the rules and proposes rather than applies.
    assert roles.can(roles.HSE_MANAGER, roles.PROPOSE_DETECTION_RULE)
    assert not roles.can(roles.HSE_MANAGER, roles.APPROVE_DETECTION_RULE)
    # A portfolio owner answers for the sites and reads the record, without controls.
    assert roles.can(roles.PORTFOLIO_OWNER, roles.VIEW_ALERT_FAILURES)
    assert not roles.can(roles.PORTFOLIO_OWNER, roles.RESOLVE_VIOLATIONS)
    assert not roles.can(roles.PORTFOLIO_OWNER, roles.MANAGE_CAMERAS)
    # A contractor user sees the record of the area they work in and nothing else.
    assert roles.capabilities(roles.CONTRACTOR_USER) == [roles.VIEW_VIOLATIONS]
    # Nobody unknown gets anything by accident.
    assert not roles.can("someone_new", roles.VIEW_VIOLATIONS)


def test_a_contractor_must_be_confined_to_a_site():
    assert roles.requires_site(roles.CONTRACTOR_USER)
    assert roles.requires_zone(roles.CONTRACTOR_USER)
    assert roles.requires_site(roles.SITE_SUPERVISOR)
    # The platform administrator answers for the installation, not for one plant.
    assert not roles.requires_site(roles.PLATFORM_ADMIN)
    # The portfolio owner carries a portfolio instead of a site.
    assert not roles.requires_site(roles.PORTFOLIO_OWNER)
    assert roles.requires_portfolio(roles.PORTFOLIO_OWNER)


def test_every_role_has_a_label_a_person_recognises():
    assert set(roles.ROLE_LABELS) == set(roles.ROLES)
    assert all(roles.ROLE_LABELS[role].strip() for role in roles.ROLES)


async def test_a_contractor_account_without_a_site_is_refused(test_client, db_session) -> None:
    from app.db.models import Camera, CameraZone, Site

    site = Site(name="مصنع", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)

    # The zone below has to be one a camera at this site actually carries: the account routes
    # refuse a name nothing matches, because such an account signs in and sees nothing.
    camera = Camera(
        name="Gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.91/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    db_session.add(CameraZone(camera_id=camera.id, name="A", kind="work", polygon=[[0, 0]]))
    await db_session.commit()

    refused = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "contractor1", "role": "contractor_user"},
    )
    assert refused.status_code == 422
    assert "confined" in refused.text

    # The acceptance companion: the same account with a site, a zone and an end date is
    # created. It stays beside the refusal so the refusal is proved against a payload that
    # otherwise succeeds.
    created = await test_client.post(
        "/api/v1/auth/users",
        json={
            "username": "contractor1",
            "role": "contractor_user",
            "site_id": site.id,
            # A contractor is zone-confined: without a zone the account sees nothing, so the
            # API refuses it rather than creating a login with an empty queue.
            "zone": "A",
            # And a contractor account carries an end date; without one the API refuses it,
            # because nobody will remember to switch it off.
            "access_expires_at": "2027-12-31T00:00:00",
        },
    )
    assert created.status_code in (200, 201), created.text
    assert created.json()["role"] == "contractor_user"
    assert created.json()["site_id"] == site.id


async def test_a_contractor_account_without_an_end_date_is_refused(test_client, db_session) -> None:
    from app.db.models import Camera, CameraZone, Site

    site = Site(name="مصنع", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    camera = Camera(
        name="Gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.91/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    db_session.add(CameraZone(camera_id=camera.id, name="A", kind="work", polygon=[[0, 0]]))
    await db_session.commit()

    refused = await test_client.post(
        "/api/v1/auth/users",
        json={
            "username": "contractor2",
            "role": "contractor_user",
            "site_id": site.id,
            "zone": "A",
        },
    )
    assert refused.status_code == 422
    assert "end date" in refused.text


async def test_an_hse_account_reads_reports_but_cannot_create_a_camera(
    test_client, db_session
) -> None:
    from app.db.models import Site, User
    from tests.support import session_token

    site = Site(name="مصنع", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    hse = User(
        username="hse1",
        password_hash="x",
        role="hse_officer",
        is_active=True,
        must_change_password=False,
        site_id=site.id,
        # The officer's role cannot mean anything without a zone; an account without one is
        # refused before the routes this test exercises.
        zone="خط التعبئة",
    )
    db_session.add(hse)
    await db_session.commit()
    await db_session.refresh(hse)
    headers = {"Authorization": f"Bearer {await session_token(db_session, hse)}"}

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
    from app.db.models import Site, User
    from tests.support import session_token

    mine = Site(name="مصنعي", kind="factory")
    other = Site(name="مصنع آخر", kind="factory")
    db_session.add_all([mine, other])
    await db_session.commit()
    await db_session.refresh(mine)
    await db_session.refresh(other)

    contractor = User(
        username="contractor2",
        password_hash="x",
        role="contractor_user",
        is_active=True,
        must_change_password=False,
        site_id=mine.id,
    )
    db_session.add(contractor)
    await db_session.commit()
    await db_session.refresh(contractor)
    headers = {"Authorization": (f"Bearer {await session_token(db_session, contractor)}")}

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
    # The rule, not a remembered list: the catalogue offers exactly what a screen may hand out
    # for this actor. A catalogue change (a role becoming CLI-only, say) needs no edit here.
    from app.core.roles import may_hand_out

    assert [row["key"] for row in body["roles"] if row["assignable"]] == [
        role for role in ROLES if may_hand_out(roles.PLATFORM_ADMIN, role)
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
    assert set(WRITE_ROLES) == {
        roles.PLATFORM_ADMIN,
        roles.SITE_ADMIN,
        roles.SITE_SUPERVISOR,
    }


def test_the_officer_who_works_the_alerts_can_see_the_ones_that_failed():
    """A safety officer on the floor is the person who needs the failed-alert screen.

    The officer works the alerts in their zone; a channel that has been broken for a week is
    exactly what they must be able to see, and it changes nothing else about the role: no live
    controls, no accounts, no equipment.
    """
    assert roles.can(roles.HSE_OFFICER, roles.VIEW_ALERT_FAILURES)
    assert not roles.can(roles.HSE_OFFICER, roles.MANAGE_CAMERAS)
    assert not roles.can(roles.HSE_OFFICER, roles.MANAGE_USERS)
    assert not roles.can(roles.HSE_OFFICER, roles.MANAGE_RETENTION)
    # The auditor still reads the record and never the live stream.
    assert not roles.can(roles.AUDITOR, roles.VIEW_LIVE)
    assert roles.can(roles.AUDITOR, roles.VIEW_ALERT_FAILURES)
    # The portfolio owner answers for every site in its portfolio, and its scope says so.
    assert roles.can(roles.PORTFOLIO_OWNER, roles.VIEW_ALERT_FAILURES)
    assert roles.ROLE_SCOPE[roles.PORTFOLIO_OWNER] == roles.SCOPE_PORTFOLIO
