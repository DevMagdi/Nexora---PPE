"""What a low-privilege account is told about a camera's address.

A camera URL can carry a username and a password. An HSE officer or a contractor who cannot manage
cameras must not be handed a credential by a screen that is only supposed to show them where the
camera is.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Camera, Site, User
from tests.support import session_token


async def _camera_with_embedded_credentials(db: AsyncSession) -> Camera:
    site = Site(name="مصنع", kind="factory")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    # A legacy row: the address itself carries the credential, which the product no longer
    # writes but has to keep reading without showing.
    camera = Camera(
        name="CAM-001",
        source_type="rtsp",
        source_uri="rtsp://plant:sup3r-secret@192.168.10.20:554/live",
        enabled_classes=["NO-Hardhat"],
        zone_mode="silent",
        site_id=site.id,
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    return camera


async def _headers(db, user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {await session_token(db, user)}"}


async def test_no_role_is_shown_credentials_in_a_camera_address(test_client, db_session) -> None:
    camera = await _camera_with_embedded_credentials(db_session)

    response = await test_client.get("/api/v1/cameras")
    assert response.status_code == 200, response.text
    shown = response.json()[0]["source_uri"]
    assert "sup3r-secret" not in shown
    assert "plant:" not in shown
    assert "@" not in shown
    # It still says where the camera is, which is what the screen needs.
    assert "192.168.10.20" in shown
    assert camera.id


async def test_a_read_only_account_gets_the_same_redacted_address(test_client, db_session) -> None:
    await _camera_with_embedded_credentials(db_session)
    site = (await db_session.execute(select_site())).scalars().first()
    hse = User(
        username="hse20",
        password_hash="x",
        role="hse_officer",
        is_active=True,
        must_change_password=False,
        site_id=site.id,
        # "hse" resolves to hse_officer, whose scope is a site and a zone: an account without
        # the zone its role requires is refused before it reaches the camera list, so the
        # fixture carries one and this test measures redaction rather than a missing scope.
        zone="خط التعبئة",
    )
    db_session.add(hse)
    await db_session.commit()
    await db_session.refresh(hse)

    response = await test_client.get("/api/v1/cameras", headers=await _headers(db_session, hse))
    assert response.status_code == 200, response.text
    shown = response.json()[0]["source_uri"]
    assert "sup3r-secret" not in shown and "@" not in shown
    assert shown == "rtsp://192.168.10.20:554/…"


def select_site():
    from sqlalchemy import select

    return select(Site)
