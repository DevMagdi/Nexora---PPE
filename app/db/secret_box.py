"""Field-level encryption for camera credentials.

Camera passwords were stored in clear inside `cameras.source_uri`, so a database dump,
a backup or a copy of the database file handed the credentials to anyone holding it.
They are now kept in one encrypted column, and the URI that stays in the row carries no
userinfo at all.

AES-GCM with a random nonce per value and a versioned prefix, so a future key or format
change can be recognised instead of silently misread. The key comes from
CAMERA_CREDENTIAL_KEY and never from the database.
"""

from __future__ import annotations

import base64
import binascii
import json
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.core.config import settings

MAGIC = b"NXCAM1"
# A second magic for values that are not camera credentials (the TOTP seed). Distinct
# so a seed blob cannot be passed off as a credential blob or the reverse.
SEED_MAGIC = b"NXSEED1"
NONCE_SIZE = 12
TAG_SIZE = 16
PREFIX = "v1:"


def encrypt_text(value: str) -> str:
    """Encrypt one short secret (a TOTP seed) with the same key, under its own magic."""
    nonce = secrets.token_bytes(NONCE_SIZE)
    encryptor = Cipher(algorithms.AES(_key()), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(SEED_MAGIC)
    ciphertext = encryptor.update(value.encode("utf-8")) + encryptor.finalize()
    return (
        PREFIX + base64.urlsafe_b64encode(SEED_MAGIC + nonce + ciphertext + encryptor.tag).decode()
    )


def decrypt_text(value: str | None) -> str:
    """Inverse of encrypt_text. Raises CredentialError rather than returning garbage."""
    if not value:
        return ""
    if not value.startswith(PREFIX):
        raise CredentialError("Stored secret uses an unknown format")
    try:
        blob = base64.urlsafe_b64decode(value[len(PREFIX) :])
    except (binascii.Error, ValueError) as exc:
        raise CredentialError("Stored secret is corrupt") from exc
    header = len(SEED_MAGIC) + NONCE_SIZE
    if len(blob) < header + TAG_SIZE or not blob.startswith(SEED_MAGIC):
        raise CredentialError("Stored secret is corrupt")
    nonce = blob[len(SEED_MAGIC) : header]
    ciphertext, tag = blob[header:-TAG_SIZE], blob[-TAG_SIZE:]
    decryptor = Cipher(algorithms.AES(_key()), modes.GCM(nonce, tag)).decryptor()
    decryptor.authenticate_additional_data(SEED_MAGIC)
    try:
        return (decryptor.update(ciphertext) + decryptor.finalize()).decode("utf-8")
    except InvalidTag as exc:
        raise CredentialError("Stored secret cannot be decrypted with this key") from exc


class CredentialError(ValueError):
    """A credential value that cannot be decrypted with the configured key."""


def _key() -> bytes:
    value = (settings.CAMERA_CREDENTIAL_KEY or "").strip()
    if not value:
        raise CredentialError(
            "CAMERA_CREDENTIAL_KEY is not set; camera credentials cannot be read or written"
        )
    try:
        key = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError) as exc:
        raise CredentialError("CAMERA_CREDENTIAL_KEY must be a URL-safe base64 key") from exc
    if len(key) != 32:
        raise CredentialError("CAMERA_CREDENTIAL_KEY must decode to exactly 32 bytes")
    return key


def encrypt_credentials(username: str | None, password: str | None) -> str:
    """Encrypt the credential pair into one opaque value."""
    payload = json.dumps({"username": username or "", "password": password or ""}).encode()
    nonce = secrets.token_bytes(NONCE_SIZE)
    encryptor = Cipher(algorithms.AES(_key()), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(MAGIC)
    ciphertext = encryptor.update(payload) + encryptor.finalize()
    blob = MAGIC + nonce + ciphertext + encryptor.tag
    return PREFIX + base64.urlsafe_b64encode(blob).decode()


def decrypt_credentials(value: str | None) -> tuple[str, str]:
    """Return (username, password). Raises CredentialError, never returns garbage."""
    if not value:
        return "", ""
    if not value.startswith(PREFIX):
        raise CredentialError("Stored camera credentials use an unknown format")
    try:
        blob = base64.urlsafe_b64decode(value[len(PREFIX) :])
    except (binascii.Error, ValueError) as exc:
        raise CredentialError("Stored camera credentials are corrupt") from exc
    header = len(MAGIC) + NONCE_SIZE
    if len(blob) < header + TAG_SIZE or not blob.startswith(MAGIC):
        raise CredentialError("Stored camera credentials are corrupt")
    nonce = blob[len(MAGIC) : header]
    ciphertext, tag = blob[header:-TAG_SIZE], blob[-TAG_SIZE:]
    decryptor = Cipher(algorithms.AES(_key()), modes.GCM(nonce, tag)).decryptor()
    decryptor.authenticate_additional_data(MAGIC)
    try:
        payload = decryptor.update(ciphertext) + decryptor.finalize()
    except InvalidTag as exc:
        raise CredentialError(
            "Stored camera credentials cannot be decrypted with the configured key"
        ) from exc
    try:
        data = json.loads(payload)
    except ValueError as exc:
        raise CredentialError("Stored camera credentials are corrupt") from exc
    return str(data.get("username", "")), str(data.get("password", ""))
