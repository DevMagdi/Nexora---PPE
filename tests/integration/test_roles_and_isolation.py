from __future__ import annotations

from app.core.auth import hash_password
from app.core.roles import requires_site, requires_zone
from app.db.models import Camera, CameraZone, Site, User
from tests.support import auth_headers


async def _token(db, user):
    return await auth_headers(db, user)


async def _user(db, name, role):
    """An account with the scope its role cannot exist without.

    Since the permission model landed, a role that needs a site (or a site and a zone) is
    refused by the API when the account has none - so a test account gets one.
    """
    site_id = None
    zone = None
    if requires_site(role):
        site = Site(name=f"{name} site", kind="factory")
        db.add(site)
        await db.commit()
        await db.refresh(site)
        site_id = site.id
    if requires_zone(role):
        zone = "خط التعبئة"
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


async def test_admin_issues_one_time_users_and_audits(test_client, db_session):
    site = Site(name="Issue site", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    response = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "site-viewer", "role": "viewer", "site_id": site.id},
    )
    assert response.status_code == 201
    issued = response.json()
    assert issued["must_change_password"] is True
    assert len(issued["initial_password"]) >= 12
    users = (await test_client.get("/api/v1/auth/users")).json()
    assert any(user["username"] == "site-viewer" for user in users)
    assert all("initial_password" not in user and "password_hash" not in user for user in users)
    reset = await test_client.post(f"/api/v1/auth/users/{issued['id']}/reset-password")
    assert reset.status_code == 200
    assert reset.json()["initial_password"] != issued["initial_password"]
    audit = (await test_client.get("/api/v1/auth/audit-log")).json()
    assert {"user.created", "user.password_reset"}.issubset({event["action"] for event in audit})
    assert all("initial_password" not in str(event["details"]) for event in audit)


async def test_disable_or_role_change_revokes_tokens(test_client, db_session):
    target = await _user(db_session, "managed-supervisor", "site_supervisor")
    old_headers = await _token(db_session, target)
    response = await test_client.patch(f"/api/v1/auth/users/{target.id}", json={"is_active": False})
    assert response.status_code == 200
    assert not response.json()["is_active"]
    assert (await test_client.get("/api/v1/auth/me", headers=old_headers)).status_code == 401


async def test_viewer_is_read_only(test_client, db_session):
    user = await _user(db_session, "readonly", "viewer")
    headers = await _token(db_session, user)
    camera = Camera(
        name="Factory gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.commit()
    # A viewer watches live and nothing else: not the record, not the configuration. The site
    # list stays readable because the live screen has to name the site it is showing.
    for endpoint in ["/violations", "/dashboard"]:
        assert (await test_client.get("/api/v1" + endpoint, headers=headers)).status_code == 403
    # The camera list and the site list stay readable: the live screen a viewer is allowed to
    # watch has to name what it is showing. Neither carries the record.
    for endpoint in ["/cameras", "/sites"]:
        assert (await test_client.get("/api/v1" + endpoint, headers=headers)).status_code == 200
    # /meta/system names the installation's checkpoint and confidence: admin and supervisor.
    for endpoint in ["/auth/users", "/auth/audit-log", "/metrics", "/meta/system"]:
        assert (await test_client.get("/api/v1" + endpoint, headers=headers)).status_code == 403
    for endpoint, payload in [
        (
            "/cameras",
            {"name": "new", "source_type": "rtsp", "source_uri": "rtsp://192.168.10.20/live"},
        ),
        ("/sites", {"name": "Factory", "kind": "factory"}),
    ]:
        assert (
            await test_client.post("/api/v1" + endpoint, headers=headers, json=payload)
        ).status_code == 403
    assert (
        await test_client.post(f"/api/v1/cameras/{camera.id}/start", headers=headers)
    ).status_code == 403
    assert (
        await test_client.delete(f"/api/v1/cameras/{camera.id}", headers=headers)
    ).status_code == 403
    assert (
        await test_client.post(
            "/api/v1/inference/image",
            headers=headers,
            files={"file": ("test.jpg", b"fixture", "image/jpeg")},
        )
    ).status_code == 403


async def test_supervisor_operates_but_cannot_administer(test_client, db_session):
    user = await _user(db_session, "safety-supervisor", "site_supervisor")
    headers = await _token(db_session, user)
    response = await test_client.post(
        "/api/v1/cameras",
        headers=headers,
        json={
            "name": "Loading bay",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.20/live",
        },
    )
    assert response.status_code == 201
    assert (
        await test_client.post(f"/api/v1/cameras/{response.json()['id']}/start", headers=headers)
    ).status_code == 200
    assert (await test_client.get("/api/v1/auth/users", headers=headers)).status_code == 403
    assert (
        await test_client.post(
            "/api/v1/sites", headers=headers, json={"name": "Warehouse", "kind": "warehouse"}
        )
    ).status_code == 403


async def test_admin_cannot_promote_through_api_or_disable_self(test_client, test_user):
    # Rule 2: an administrator may not mint an account at its own level, so a second
    # administrator is refused outright rather than by a validation error.
    response = await test_client.post(
        # Provisioning an administrator is the CLI's job, so the request model does not accept
        # the name at all: the API answers a validation error rather than a permission one.
        "/api/v1/auth/users",
        json={"username": "new-admin", "role": "platform_admin"},
    )
    assert response.status_code == 403
    # A platform administrator trying to mint another one is stopped by the level rule: the
    # command-line message belongs to the roles that are CLI-only at every level (a service
    # account), and saying it here would suggest the CLI is a way around the level.
    assert "cannot create or change" in response.json()["detail"]
    assert (
        await test_client.post(
            "/api/v1/auth/users", json={"username": "new-user", "sector": "obsolete"}
        )
    ).status_code == 422
    # Forbidden, not a bad request: the input is well formed and the policy refuses it. The
    # status this test used to assert was the bug the end-to-end spec caught.
    for body in [{"role": "viewer"}, {"is_active": False}]:
        assert (
            await test_client.patch(f"/api/v1/auth/users/{test_user.id}", json=body)
        ).status_code == 403


async def test_audit_pagination_validation(test_client):
    for params in [{"page": 0}, {"page_size": 201}]:
        assert (await test_client.get("/api/v1/auth/audit-log", params=params)).status_code == 422


async def test_a_site_administrator_cannot_create_an_account_in_another_site(
    test_client, db_session
):
    """The site is the tenant boundary, so it holds on the administrative path too.

    The response to a created account carries its initial password. Without this check a site
    administrator created an account in another plant, was handed the password, and could sign
    in as it - one site's administrator reading another site's record.
    """
    home = Site(name="Home plant", kind="factory")
    other = Site(name="Other plant", kind="factory")
    db_session.add_all([home, other])
    await db_session.commit()
    await db_session.refresh(home)
    await db_session.refresh(other)

    admin = await _user(db_session, "site-a-admin", "site_admin")
    admin.site_id = home.id
    await db_session.commit()
    headers = await _token(db_session, admin)

    foreign = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "intruder", "role": "viewer", "site_id": other.id},
        headers=headers,
    )
    assert foreign.status_code == 403
    assert "that site only" in foreign.json()["detail"]

    own = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "colleague", "role": "viewer", "site_id": home.id},
        headers=headers,
    )
    assert own.status_code == 201


async def test_a_contractor_administrator_cannot_create_the_clients_own_roles(
    test_client, db_session
):
    """A contractor administrator administers contractors.

    Level ordering alone let it mint a viewer (level 20 is below its own 30), which is a role
    the client's own staff hold, not the contractor's to hand out.
    """
    site = Site(name="Contractor site", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)

    # The zone the contractor's own staff are confined to has to exist on a camera at that
    # site: the account routes refuse a zone no camera carries, because such an account sees
    # nothing and says nothing.
    camera = Camera(
        name="Contractor gate",
        source_type="rtsp",
        source_uri="rtsp://192.168.10.90/live",
        site_id=site.id,
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    db_session.add(CameraZone(camera_id=camera.id, name="A", kind="work", polygon=[[0, 0]]))
    await db_session.commit()

    contractor = await _user(db_session, "contractor-admin", "contractor_admin")
    contractor.site_id = site.id
    await db_session.commit()
    headers = await _token(db_session, contractor)

    viewer = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "client-viewer", "role": "viewer", "site_id": site.id},
        headers=headers,
    )
    assert viewer.status_code == 403

    own_kind = await test_client.post(
        "/api/v1/auth/users",
        # contractor_user is a zone-confined role, so the account carries a zone: without one
        # it could see nothing, and the API now refuses to create it at all.
        json={
            "username": "contractor-worker",
            "role": "contractor_user",
            "site_id": site.id,
            "zone": "A",
            "access_expires_at": "2027-12-31T00:00:00",
        },
        headers=headers,
    )
    assert own_kind.status_code == 201


async def test_the_catalogue_says_which_roles_this_actor_may_hand_out(test_client, db_session):
    """The create form asks the catalogue, and the catalogue answers with the server's rule.

    The console kept its own opinion about who may hand out what, which is how a contractor
    administrator was offered roles the API refused on submit. The rule is ``may_assign``, and
    the catalogue now publishes its answer per reader, so a screen that lists only the
    assignable roles cannot promise more than the API will do.
    """
    contractor = await _user(db_session, "catalogue-contractor", "contractor_admin")
    contractor_headers = await _token(db_session, contractor)
    contractor_view = await test_client.get("/api/v1/auth/roles", headers=contractor_headers)
    assert contractor_view.status_code == 200
    contractor_roles = {role["key"]: role["assignable"] for role in contractor_view.json()["roles"]}
    # The rule, not a remembered set: the catalogue offers exactly what a screen may hand out
    # for this actor, and the API refuses a role it does not offer.
    from app.core.roles import ROLES, may_hand_out

    assert {key for key, ok in contractor_roles.items() if ok} == {
        role for role in ROLES if may_hand_out("contractor_admin", role)
    }
    refused = await test_client.post(
        "/api/v1/auth/users",
        json={"username": "contractor-machine", "role": "service_account", "site_id": 1},
        headers=contractor_headers,
    )
    assert refused.status_code == 403, refused.text
    # The real rule, not the level: no screen can issue this account at any level, so the
    # message names the command that can instead of sending the operator level-hunting.
    # A stable marker, not a claim about wording: the refusal names the command that provisions
    # the account, which is the behaviour that matters.
    assert "create-user" in refused.text
    # The whole catalogue is still published, so a screen can still name a role it may not hand
    # out - the list it offers is a filter on this answer, not a second list.
    assert "site_admin" in contractor_roles
    assert contractor_roles["site_admin"] is False

    admin = await _user(db_session, "catalogue-admin", "platform_admin")
    admin_headers = await _token(db_session, admin)
    admin_view = await test_client.get("/api/v1/auth/roles", headers=admin_headers)
    assert admin_view.status_code == 200
    admin_roles = {role["key"]: role["assignable"] for role in admin_view.json()["roles"]}
    assert {key for key, ok in admin_roles.items() if ok} == {
        role for role in ROLES if may_hand_out("platform_admin", role)
    }
    # The two the CLI owns, and only those, are absent from every screen's list.
    from app.core.roles import CLI_ONLY_ROLES

    assert {key for key, ok in admin_roles.items() if not ok} >= set(CLI_ONLY_ROLES)
    assert admin_roles["viewer"] is True
    assert admin_roles["site_admin"] is True


async def test_a_zone_confined_account_cannot_exist_without_a_zone(test_client, db_session):
    """The misconfiguration that made two violations invisible is refused, not created.

    A zone-requiring account with no zone sees nothing - deny closed, which is right - but it
    used to be creatable, and then the empty queue read as "nothing to do". It is refused at
    creation, refused when an existing one is cleared, and still allowed with a zone.
    """
    site = Site(name="مصنع الزون", kind="factory", location="الجيزة")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)

    refused = await test_client.post(
        "/api/v1/auth/users",
        json={
            "username": "officer-nozone-new",
            "role": "hse_officer",
            "site_id": site.id,
        },
    )
    assert refused.status_code == 422, refused.text
    assert "zone" in refused.text.lower()

    # The zone has to exist on a camera at the site, which is the second half of the same rule.
    camera = Camera(
        name="Zone gate",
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

    allowed = await test_client.post(
        "/api/v1/auth/users",
        json={
            "username": "officer-zoned-new",
            "role": "hse_officer",
            "site_id": site.id,
            "zone": "A",
        },
    )
    assert allowed.status_code == 201, allowed.text

    account_id = allowed.json()["id"]
    cleared = await test_client.patch(f"/api/v1/auth/users/{account_id}", json={"zone": ""})
    assert cleared.status_code == 422, cleared.text


async def test_a_violation_outside_every_zone_is_still_seen_at_its_site(test_client, db_session):
    """A safety record is never invisible because its camera had no polygon.

    A detection outside every drawn polygon - or from a camera whose zones were never configured
    - is stored with `zone` NULL. Matching the zone alone hid those rows from every zone-scoped
    account, and the safety officer is always zone-scoped, so the alert nobody drew a polygon for
    was the alert nobody could see. They are visible to every zone-scoped account at the same
    site, and still not visible across sites.
    """
    from datetime import timedelta

    from app.db.models import Violation, utc_now

    home = Site(name="مصنع بلا مناطق", kind="factory")
    other = Site(name="مصنع آخر", kind="factory")
    db_session.add_all([home, other])
    await db_session.commit()
    await db_session.refresh(home)
    await db_session.refresh(other)

    home_camera = Camera(name="home cam", site_id=home.id, source_type="file", source_uri="a.mp4")
    other_camera = Camera(
        name="other cam", site_id=other.id, source_type="file", source_uri="b.mp4"
    )
    db_session.add_all([home_camera, other_camera])
    await db_session.commit()
    await db_session.refresh(home_camera)
    await db_session.refresh(other_camera)

    now = utc_now()
    unzoned = Violation(
        camera_id=home_camera.id,
        violation_type="NO-Hardhat",
        zone=None,
        confidence=0.9,
        timestamp=now - timedelta(minutes=5),
    )
    elsewhere = Violation(
        camera_id=other_camera.id,
        violation_type="NO-Vest",
        zone=None,
        confidence=0.9,
        timestamp=now - timedelta(minutes=5),
    )
    db_session.add_all([unzoned, elsewhere])
    await db_session.commit()

    officer = User(
        username="officer-unzoned",
        role="hse_officer",
        site_id=home.id,
        zone="خط التعبئة",
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db_session.add(officer)
    await db_session.commit()
    await db_session.refresh(officer)
    headers = await auth_headers(db_session, officer)

    queue = await test_client.get("/api/v1/violations/queue", headers=headers)
    assert queue.status_code == 200, queue.text
    seen = {row["id"] for row in queue.json()["open"]}
    assert unzoned.id in seen, "an unzoned violation at this officer's site must be visible"
    assert elsewhere.id not in seen, "a violation at another site must not be"

    detail = await test_client.get(f"/api/v1/violations/{unzoned.id}", headers=headers)
    assert detail.status_code == 200, detail.text
