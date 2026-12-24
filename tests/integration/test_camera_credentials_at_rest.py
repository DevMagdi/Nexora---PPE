"""What a client's database dump contains, and what happens when the key is wrong.

The password must not appear anywhere in the row, the API must never return it, and a
row that cannot be decrypted must fail that one camera with a clear message instead of
taking the process down.
"""

from __future__ import annotations

import base64
import secrets

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.camera.credential_store import effective_source_uri
from app.core.config import Settings, settings
from app.db.models import Base, Camera
from app.db.secret_box import CredentialError, decrypt_credentials

SECRET = "Client-Camera-Secret-91"
PAYLOAD = {
    "name": "Gate camera",
    "source_type": "rtsp",
    "source_uri": f"rtsp://operator:{SECRET}@192.168.10.20:554/live",
    "site_id": None,
    "enabled_classes": ["helmet"],
}


@pytest.fixture
def key(monkeypatch):
    value = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", value)
    return value


async def test_a_dump_of_the_row_does_not_contain_the_password(test_client, db_session, key):
    created = await test_client.post("/api/v1/cameras", json=PAYLOAD)
    assert created.status_code == 201

    rows = (await db_session.execute(text("SELECT * FROM cameras"))).fetchall()
    dumped = "\n".join(str(value) for row in rows for value in row)

    assert SECRET not in dumped
    assert "operator" not in dumped
    assert "rtsp://192.168.10.20:554/live" in dumped


async def test_the_api_never_returns_the_credential(test_client, db_session, key):
    created = await test_client.post("/api/v1/cameras", json=PAYLOAD)
    camera_id = created.json()["id"]

    for response in (
        created,
        await test_client.get(f"/api/v1/cameras/{camera_id}"),
        await test_client.get("/api/v1/cameras"),
    ):
        assert SECRET not in response.text
        assert "operator" not in response.text


async def test_the_openable_uri_still_carries_the_credentials(test_client, db_session, key):
    created = await test_client.post("/api/v1/cameras", json=PAYLOAD)
    camera_id = created.json()["id"]
    camera = await db_session.get(Camera, camera_id)

    assert camera.source_uri == "rtsp://192.168.10.20:554/live"
    assert SECRET in effective_source_uri(camera)
    assert decrypt_credentials(camera.source_credentials_enc, camera_id=camera.id) == (
        "operator",
        SECRET,
    )


async def test_editing_the_uri_keeps_the_stored_password(test_client, db_session, key):
    created = await test_client.post("/api/v1/cameras", json=PAYLOAD)
    camera_id = created.json()["id"]

    updated = await test_client.put(
        f"/api/v1/cameras/{camera_id}",
        json={"source_uri": "rtsp://192.168.10.20:554/hallway"},
    )
    assert updated.status_code == 200

    camera = await db_session.get(Camera, camera_id)
    await db_session.refresh(camera)
    assert camera.source_uri == "rtsp://192.168.10.20:554/hallway"
    assert decrypt_credentials(camera.source_credentials_enc, camera_id=camera.id) == (
        "operator",
        SECRET,
    )


async def test_clearing_credentials_removes_them(test_client, db_session, key):
    created = await test_client.post("/api/v1/cameras", json=PAYLOAD)
    camera_id = created.json()["id"]

    cleared = await test_client.put(
        f"/api/v1/cameras/{camera_id}", json={"clear_credentials": True}
    )
    assert cleared.status_code == 200

    camera = await db_session.get(Camera, camera_id)
    await db_session.refresh(camera)
    assert camera.source_credentials_enc is None
    assert effective_source_uri(camera) == "rtsp://192.168.10.20:554/live"


def test_production_refuses_to_start_without_the_key(monkeypatch):
    with pytest.raises(ValueError, match="CAMERA_CREDENTIAL_KEY"):
        Settings(
            _env_file=None,
            APP_ENV="prod",
            JWT_SECRET=secrets.token_urlsafe(48),
            BOOTSTRAP_PASSWORD="Str0ng-Bootstrap-Pass-2026",
            BACKUP_ENCRYPTION_KEY=base64.urlsafe_b64encode(secrets.token_bytes(32))
            .decode()
            .rstrip("="),
            ALLOWED_RTSP_PREFIXES="rtsp://192.168.10.20:554",
            CORS_ORIGINS="https://nexora.site.lan",
            ALLOWED_HOSTS="nexora.site.lan",
        )


async def test_a_row_that_cannot_be_decrypted_fails_only_that_camera(tmp_path, monkeypatch, key):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'bad.db'}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", factory)
    async with factory() as session:
        camera = Camera(
            name="Rotated key",
            source_type="rtsp",
            source_uri="rtsp://192.168.10.20:554/live",
            source_credentials_enc="v1:bm90LWEtcmVhbC12YWx1ZQ==",
            enabled_classes=["helmet"],
            is_active=True,
        )
        session.add(camera)
        await session.commit()
        camera_id = camera.id

    from app.camera.manager import CameraManager

    class _Detector:
        def detect(self, frame):
            return []

    manager = CameraManager(_Detector())
    await manager.start()  # must not raise: one bad row cannot stop the app

    async with factory() as session:
        stored = await session.get(Camera, camera_id)
        assert stored.is_active is True
        assert "CAMERA_CREDENTIAL_KEY" in (stored.last_error or "")
        assert "v1:" not in (stored.last_error or "")
    await manager.stop()
    await engine.dispose()


def test_the_credential_error_never_quotes_the_value(key):
    with pytest.raises(CredentialError) as excinfo:
        decrypt_credentials("v1:bm90LWEtcmVhbC12YWx1ZQ==", camera_id=1)

    assert "bm90" not in str(excinfo.value)


async def test_a_credential_copied_to_another_camera_does_not_open(test_client, db_session, key):
    """The binding the row carries, proved through the path the worker uses to open a camera."""
    first = (await test_client.post("/api/v1/cameras", json=PAYLOAD)).json()
    second = (
        await test_client.post(
            "/api/v1/cameras",
            json={
                **PAYLOAD,
                "name": "Dock camera",
                "source_uri": "rtsp://192.168.10.21:554/live",
            },
        )
    ).json()

    stolen = (
        await db_session.execute(
            text("SELECT source_credentials_enc FROM cameras WHERE id = :id"),
            {"id": first["id"]},
        )
    ).scalar_one()
    await db_session.execute(
        text("UPDATE cameras SET source_credentials_enc = :enc WHERE id = :id"),
        {"enc": stolen, "id": second["id"]},
    )
    await db_session.commit()

    row = await db_session.get(Camera, second["id"])
    with pytest.raises(CredentialError):
        effective_source_uri(row)
