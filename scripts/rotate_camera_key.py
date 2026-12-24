#!/usr/bin/env python3
"""Re-key the stored camera credentials, and seal each one to its own camera row.

    CAMERA_CREDENTIAL_KEY_OLD=<current key> CAMERA_CREDENTIAL_KEY=<new key> \
        python scripts/rotate_camera_key.py

Every camera credential is decrypted with the old key, encrypted again with the new key and
bound to that camera's id, then read back once to prove the new value opens. The whole run is
one transaction: if any row cannot be decrypted, nothing is written and the exit code is 1, so
a half-rotated table is not a state this can leave behind.

With no CAMERA_CREDENTIAL_KEY_OLD the script only rebinds: it rewrites values written before
the camera-id binding existed (v1) into bound values (v2) under the same key. That is the
migration step for an installation that upgraded in place.

Secrets come from the environment, never from the command line: an argument is visible in the
process list and lands in shell history.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.db.audit import add_audit_event
from app.db.models import Camera
from app.db.secret_box import CredentialError, decrypt_credentials, encrypt_credentials


def _key_from_env(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    if not value:
        raise SystemExit(f"{name} is not set")
    return value


async def rotate(old_key: str, new_key: str, *, dry_run: bool) -> int:
    engine = create_async_engine(settings.DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    rotated = 0
    already = 0
    failed: list[tuple[int, str]] = []
    try:
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Camera.id, Camera.source_credentials_enc).where(
                        Camera.source_credentials_enc.is_not(None)
                    )
                )
            ).all()
            for camera_id, value in rows:
                # Read with the old key, write with the new one, both bound to this camera.
                settings.CAMERA_CREDENTIAL_KEY = old_key
                try:
                    username, password = decrypt_credentials(value, camera_id=camera_id)
                except CredentialError as exc:
                    settings.CAMERA_CREDENTIAL_KEY = new_key
                    try:
                        decrypt_credentials(value, camera_id=camera_id)
                    except CredentialError:
                        failed.append((camera_id, str(exc)))
                        continue
                    already += 1
                    continue
                settings.CAMERA_CREDENTIAL_KEY = new_key
                fresh = encrypt_credentials(username, password, camera_id=camera_id)
                # Prove the new value opens before it is stored, not after.
                if decrypt_credentials(fresh, camera_id=camera_id) != (username, password):
                    failed.append((camera_id, "the re-encrypted value did not read back"))
                    continue
                if not dry_run:
                    camera = await session.get(Camera, camera_id)
                    if camera is not None:
                        camera.source_credentials_enc = fresh
                rotated += 1
            if failed:
                await session.rollback()
            elif not dry_run:
                await add_audit_event(
                    session,
                    "camera.credentials_rotated",
                    target_type="installation",
                    target_id="cameras",
                    details={"rotated": rotated, "already_on_new_key": already},
                )
                await session.commit()
    finally:
        await engine.dispose()

    print(f"cameras with credentials: {rotated + already + len(failed)}")
    print(f"rotated: {rotated}{' (dry run, nothing written)' if dry_run else ''}")
    print(f"already on the new key: {already}")
    if failed:
        print(f"could not rotate: {len(failed)}", file=sys.stderr)
        for camera_id, reason in failed:
            print(f"  camera {camera_id}: {reason}", file=sys.stderr)
        print("nothing was written", file=sys.stderr)
        return 1
    return 0


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="decrypt and re-encrypt in memory only, writing nothing",
    )
    args = parser.parse_args()
    new_key = _key_from_env("CAMERA_CREDENTIAL_KEY")
    old_key = (os.environ.get("CAMERA_CREDENTIAL_KEY_OLD") or "").strip() or new_key
    return await rotate(old_key, new_key, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
