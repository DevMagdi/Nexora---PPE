from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.alert_sounds import DEFAULT_ALERT_SOUNDS, alert_type_keys
from app.core.auth import hash_password
from app.db.models import AlertSoundSetting, AuditLog, Camera, Site, User
from tests.support import auth_headers


async def _bearer(db, user: User) -> dict[str, str]:
    return await auth_headers(db, user)


async def _account(db, name: str, role: str, site_id: int | None = None) -> User:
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


async def _site(db, name: str) -> Site:
    site = Site(name=name, kind="factory", location="Industrial zone")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _camera(db, name: str, site_id: int) -> Camera:
    camera = Camera(
        name=name,
        source_type="rtsp",
        source_uri="rtsp://192.168.10.20/live",
        site_id=site_id,
        enabled_classes=["helmet"],
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    return camera


@pytest.fixture
async def estate(db_session):
    site_a = await _site(db_session, "Site A")
    site_b = await _site(db_session, "Site B")
    camera_a = await _camera(db_session, "Gate A", site_a.id)
    camera_b = await _camera(db_session, "Gate B", site_b.id)
    admin = await _account(db_session, "sound.admin", "platform_admin")
    supervisor_a = await _account(db_session, "sound.sup.a", "site_supervisor", site_a.id)
    viewer = await _account(db_session, "sound.viewer", "viewer")
    return {
        "site_a": site_a,
        "site_b": site_b,
        "camera_a": camera_a,
        "camera_b": camera_b,
        "admin": admin,
        "supervisor_a": supervisor_a,
        "viewer": viewer,
    }


async def test_reading_settings_needs_authentication(anon_client, db_session):
    assert (await anon_client.get("/api/v1/alert-sounds")).status_code == 401


async def test_defaults_are_one_distinct_sound_per_alert_type(test_client, estate, db_session):
    response = await test_client.get(
        "/api/v1/alert-sounds", headers=await _bearer(db_session, estate["admin"])
    )
    assert response.status_code == 200
    body = response.json()
    assert [item["key"] for item in body["sounds"]] == [
        "chime",
        "beep",
        "siren",
        "pulse",
        "alarm",
    ]
    assert [item["key"] for item in body["alert_types"]] == alert_type_keys()
    assert set(body["defaults"]) == set(alert_type_keys())
    # Five built-in sounds now serve nine alert types, so the guarantee is the one that
    # matters operationally: a PPE rule never changes sound because a zone feature arrived,
    # and the four verdicts of a restricted zone are never confusable with each other.
    played = {key: body["defaults"][key]["sound"] for key in alert_type_keys()}
    ppe = {key: played[key] for key in played if not key.startswith("restricted_zone")}
    assert len(set(ppe.values())) == len(ppe), "each PPE rule keeps its own sound"
    zone_verdicts = {key: played[key] for key in played if key.startswith("restricted_zone")}
    assert len(set(zone_verdicts.values())) == len(zone_verdicts), (
        "the zone verdicts must not sound like each other"
    )
    assert (
        zone_verdicts["restricted_zone_authorized"] != zone_verdicts["restricted_zone_unauthorized"]
    )
    assert body["defaults"]["NO-Hardhat"]["sound"] == DEFAULT_ALERT_SOUNDS["NO-Hardhat"]
    assert body["defaults"]["NO-Hardhat"]["source"] == "builtin"
    assert set(body["cameras"]) == {str(estate["camera_a"].id), str(estate["camera_b"].id)}
    assert body["overrides"] == []


async def test_a_site_override_changes_one_site_and_not_the_other(test_client, estate, db_session):
    headers = await _bearer(db_session, estate["admin"])
    response = await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "site",
            "site_id": estate["site_a"].id,
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": True,
        },
    )
    assert response.status_code == 200
    body = (await test_client.get("/api/v1/alert-sounds", headers=headers)).json()
    changed = body["sites"][str(estate["site_a"].id)]["NO-Hardhat"]
    untouched = body["sites"][str(estate["site_b"].id)]["NO-Hardhat"]
    assert (changed["sound"], changed["source"]) == ("beep", "site")
    assert untouched["source"] == "builtin"
    assert untouched["sound"] == DEFAULT_ALERT_SOUNDS["NO-Hardhat"]
    # Another alert type in the changed site keeps its own default.
    assert body["sites"][str(estate["site_a"].id)]["NO-Safety Vest"]["source"] == "builtin"


async def test_a_camera_override_wins_and_can_mute(test_client, estate, db_session):
    headers = await _bearer(db_session, estate["admin"])
    await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "site",
            "site_id": estate["site_a"].id,
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": True,
        },
    )
    response = await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "camera",
            "camera_id": estate["camera_a"].id,
            "alert_type": "NO-Hardhat",
            "sound": "pulse",
            "enabled": False,
        },
    )
    assert response.status_code == 200
    body = (await test_client.get("/api/v1/alert-sounds", headers=headers)).json()
    camera_a = body["cameras"][str(estate["camera_a"].id)]["NO-Hardhat"]
    camera_b = body["cameras"][str(estate["camera_b"].id)]["NO-Hardhat"]
    assert (camera_a["sound"], camera_a["enabled"], camera_a["source"]) == (
        "pulse",
        False,
        "camera",
    )
    assert (camera_b["sound"], camera_b["source"]) == (
        DEFAULT_ALERT_SOUNDS["NO-Hardhat"],
        "builtin",
    )


async def test_resolve_endpoint_answers_for_a_camera(test_client, estate, db_session):
    headers = await _bearer(db_session, estate["admin"])
    await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "camera",
            "camera_id": estate["camera_a"].id,
            "alert_type": "NO-Safety Vest",
            "sound": "siren",
            "enabled": True,
        },
    )
    response = await test_client.get(
        "/api/v1/alert-sounds/resolve",
        headers=headers,
        params={"alert_type": "NO-Safety Vest", "camera_id": estate["camera_a"].id},
    )
    assert response.status_code == 200
    assert response.json() == {"sound": "siren", "enabled": True, "source": "camera"}
    other = await test_client.get(
        "/api/v1/alert-sounds/resolve",
        headers=headers,
        params={"alert_type": "NO-Safety Vest", "camera_id": estate["camera_b"].id},
    )
    assert other.json()["source"] == "builtin"


async def test_upsert_replaces_instead_of_stacking(test_client, estate, db_session):
    headers = await _bearer(db_session, estate["admin"])
    for sound in ("beep", "alarm"):
        await test_client.put(
            "/api/v1/alert-sounds",
            headers=headers,
            json={
                "scope": "default",
                "alert_type": "NO-Boot",
                "sound": sound,
                "enabled": True,
            },
        )
    rows = (await db_session.execute(select(AlertSoundSetting))).scalars().all()
    assert len(rows) == 1
    assert rows[0].sound == "alarm"
    body = (await test_client.get("/api/v1/alert-sounds", headers=headers)).json()
    assert body["defaults"]["NO-Boot"]["sound"] == "alarm"


async def test_clearing_an_override_falls_back_to_the_scope_above(test_client, estate, db_session):
    headers = await _bearer(db_session, estate["admin"])
    await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "site",
            "site_id": estate["site_a"].id,
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": True,
        },
    )
    cleared = await test_client.delete(
        "/api/v1/alert-sounds",
        headers=headers,
        params={"scope": "site", "site_id": estate["site_a"].id, "alert_type": "NO-Hardhat"},
    )
    assert cleared.status_code == 204
    body = (await test_client.get("/api/v1/alert-sounds", headers=headers)).json()
    assert body["sites"][str(estate["site_a"].id)]["NO-Hardhat"]["source"] == "builtin"
    assert body["overrides"] == []
    again = await test_client.delete(
        "/api/v1/alert-sounds",
        headers=headers,
        params={"scope": "site", "site_id": estate["site_a"].id, "alert_type": "NO-Hardhat"},
    )
    assert again.status_code == 404


async def test_a_viewer_cannot_change_a_sound(test_client, estate, db_session):
    response = await test_client.put(
        "/api/v1/alert-sounds",
        headers=await _bearer(db_session, estate["viewer"]),
        json={
            "scope": "default",
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": True,
        },
    )
    assert response.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        {"scope": "default", "alert_type": "NO-Hardhat", "sound": "airhorn", "enabled": True},
        {"scope": "default", "alert_type": "NO-Helmet", "sound": "beep", "enabled": True},
        {"scope": "site", "alert_type": "NO-Hardhat", "sound": "beep", "enabled": True},
        {
            "scope": "camera",
            "site_id": 1,
            "camera_id": 1,
            "alert_type": "NO-Hardhat",
            "sound": "beep",
        },
        {"scope": "default", "site_id": 1, "alert_type": "NO-Hardhat", "sound": "beep"},
    ],
)
async def test_invalid_writes_are_rejected(test_client, estate, payload, db_session):
    response = await test_client.put(
        "/api/v1/alert-sounds", headers=await _bearer(db_session, estate["admin"]), json=payload
    )
    assert response.status_code == 422


async def test_a_site_scoped_account_stays_inside_its_site(test_client, estate, db_session):
    headers = await _bearer(db_session, estate["supervisor_a"])
    own_site = await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "site",
            "site_id": estate["site_a"].id,
            "alert_type": "NO-Hardhat",
            "sound": "pulse",
            "enabled": True,
        },
    )
    assert own_site.status_code == 200
    tenant_default = await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "default",
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": True,
        },
    )
    assert tenant_default.status_code == 403
    other_site = await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "site",
            "site_id": estate["site_b"].id,
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": True,
        },
    )
    assert other_site.status_code == 404
    other_camera = await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "camera",
            "camera_id": estate["camera_b"].id,
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": True,
        },
    )
    assert other_camera.status_code == 404
    body = (await test_client.get("/api/v1/alert-sounds", headers=headers)).json()
    assert list(body["sites"]) == [str(estate["site_a"].id)]
    assert list(body["cameras"]) == [str(estate["camera_a"].id)]
    assert {row["site_id"] for row in body["overrides"]} == {estate["site_a"].id}


async def test_every_change_is_audited(test_client, estate, db_session):
    await test_client.put(
        "/api/v1/alert-sounds",
        headers=await _bearer(db_session, estate["admin"]),
        json={
            "scope": "camera",
            "camera_id": estate["camera_a"].id,
            "alert_type": "NO-Gloves",
            "sound": "chime",
            "enabled": True,
        },
    )
    rows = (await db_session.execute(select(AuditLog))).scalars().all()
    updated = [row for row in rows if row.action == "alert_sound.updated"]
    assert len(updated) == 1
    details = updated[0].details
    assert details["alert_type"] == "NO-Gloves"
    assert details["sound"] == "chime"
    assert details["camera_id"] == estate["camera_a"].id
    assert updated[0].actor_user_id == estate["admin"].id


async def test_only_an_administrator_touches_the_tenant_default(
    test_client, estate, db_session
) -> None:
    """The sound every site starts from is an installation decision, not a shift one."""
    from app.db.models import Site

    site = Site(name="Sound plant", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    supervisor = await _account(db_session, "sound-super", "site_supervisor", site.id)
    response = await test_client.put(
        "/api/v1/alert-sounds",
        headers=await _bearer(db_session, supervisor),
        json={"scope": "default", "alert_type": "NO-Hardhat", "sound": "beep", "enabled": True},
    )
    assert response.status_code == 403
    assert "tenant default" in response.json()["detail"]


async def test_a_supervisor_can_change_a_sound_but_not_silence_it(
    test_client, estate, db_session
) -> None:
    supervisor = await _account(db_session, "sound-super-2", "site_supervisor", estate["site_a"].id)
    headers = await _bearer(db_session, supervisor)

    changed = await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "site",
            "site_id": estate["site_a"].id,
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": True,
        },
    )
    assert changed.status_code == 200, changed.text

    muted = await test_client.put(
        "/api/v1/alert-sounds",
        headers=headers,
        json={
            "scope": "site",
            "site_id": estate["site_a"].id,
            "alert_type": "NO-Hardhat",
            "sound": "beep",
            "enabled": False,
        },
    )
    assert muted.status_code == 403
    assert muted.json()["detail"] == "Only an administrator can silence an alert type"


async def test_an_administrator_can_silence_an_alert_type(test_client, estate, db_session) -> None:
    muted = await test_client.put(
        "/api/v1/alert-sounds",
        headers=await _bearer(db_session, estate["admin"]),
        json={
            "scope": "camera",
            "camera_id": estate["camera_a"].id,
            "alert_type": "NO-Gloves",
            "sound": "beep",
            "enabled": False,
        },
    )
    assert muted.status_code == 200, muted.text
    assert muted.json()["enabled"] is False
