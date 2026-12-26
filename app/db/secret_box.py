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
from app.core.logging import get_logger

# v1 bound the blob to nothing but a format marker, so a credential value copied from one
# camera row to another still opened. v2 puts the camera's id in the associated data, and
# the tag then fails on any other row.
MAGIC = b"NXCAM1"
BOUND_MAGIC = b"NXCAM2"
# A second magic for values that are not camera credentials (the TOTP seed). Distinct
# so a seed blob cannot be passed off as a credential blob or the reverse.
logger = get_logger(__name__)
SEED_MAGIC = b"NXSEED1"
NONCE_SIZE = 12
TAG_SIZE = 16
PREFIX = "v1:"
BOUND_PREFIX = "v2:"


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


def ensure_secret_encryption_key() -> None:
    """Say what is missing when the key that protects stored secrets is not set.

    The TOTP seed an administrator enrols at first sign-in is stored in the same box as the
    camera credentials, so a missing key is not a camera problem: the first sign-in of a new
    install fails while enrolling, with a traceback in a place nobody looks. Outside
    development that is a refusal, exactly like the other explicitly configured secrets; in
    development it is a warning, because a trial install has to come up and the JWT secret is
    already handled that way - the difference is that this one is discovered at the login form
    rather than at the next restart.
    """
    try:
        _key()
        return
    except CredentialError as exc:
        message = (
            "CAMERA_CREDENTIAL_KEY is not set. It encrypts the camera credentials held in the "
            "database and the TOTP seed an administrator enrols at first sign-in, so the first "
            "sign-in of a new install will fail until it is. Generate one and set it in .env: "
            'python -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())" '
            "- and keep it: a new key cannot read values written with the old one."
        )
        if settings.APP_ENV != "dev":
            raise RuntimeError(message) from exc
        logger.warning(message)


def _camera_aad(camera_id: int | str) -> bytes:
    """The camera id, sealed into the value so it cannot be moved to another camera."""
    try:
        number = int(camera_id)
    except (TypeError, ValueError) as exc:
        raise CredentialError("Camera credentials must be bound to a camera id") from exc
    return BOUND_MAGIC + b"|" + str(number).encode("ascii")


def credentials_are_bound(value: str | None) -> bool:
    """True when a stored value is sealed to its camera row (v2), not just to the key (v1)."""
    return bool(value) and value.startswith(BOUND_PREFIX)


def encrypt_credentials(username: str | None, password: str | None, *, camera_id: int | str) -> str:
    """Encrypt the credential pair into one opaque value bound to this camera row."""
    payload = json.dumps({"username": username or "", "password": password or ""}).encode()
    nonce = secrets.token_bytes(NONCE_SIZE)
    encryptor = Cipher(algorithms.AES(_key()), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(_camera_aad(camera_id))
    ciphertext = encryptor.update(payload) + encryptor.finalize()
    blob = BOUND_MAGIC + nonce + ciphertext + encryptor.tag
    return BOUND_PREFIX + base64.urlsafe_b64encode(blob).decode()


def decrypt_credentials(value: str | None, *, camera_id: int | str) -> tuple[str, str]:
    """Return (username, password) for this camera. Raises CredentialError, never garbage.

    A value sealed to a different camera is refused: that is the point of the binding, and it
    is what stops a copy of the database from pointing one plant's camera at another's feed.
    """
    if not value:
        return "", ""
    if value.startswith(BOUND_PREFIX):
        magic = BOUND_MAGIC
        aad = _camera_aad(camera_id)
        prefix = BOUND_PREFIX
        mismatch = (
            "Stored camera credentials do not open for this camera: the key does not match "
            "or the value belongs to another camera"
        )
    elif value.startswith(PREFIX):
        # Written before the binding existed. Still readable under the same key so a running
        # installation is not cut off; the rotation script rebinds every row to v2.
        magic = MAGIC
        aad = MAGIC
        prefix = PREFIX
        mismatch = "Stored camera credentials cannot be decrypted with the configured key"
    else:
        raise CredentialError("Stored camera credentials use an unknown format")
    try:
        blob = base64.urlsafe_b64decode(value[len(prefix) :])
    except (binascii.Error, ValueError) as exc:
        raise CredentialError("Stored camera credentials are corrupt") from exc
    header = len(magic) + NONCE_SIZE
    if len(blob) < header + TAG_SIZE or not blob.startswith(magic):
        raise CredentialError("Stored camera credentials are corrupt")
    nonce = blob[len(magic) : header]
    ciphertext, tag = blob[header:-TAG_SIZE], blob[-TAG_SIZE:]
    decryptor = Cipher(algorithms.AES(_key()), modes.GCM(nonce, tag)).decryptor()
    decryptor.authenticate_additional_data(aad)
    try:
        payload = decryptor.update(ciphertext) + decryptor.finalize()
    except InvalidTag as exc:
        raise CredentialError(mismatch) from exc
    try:
        data = json.loads(payload)
    except ValueError as exc:
        raise CredentialError("Stored camera credentials are corrupt") from exc
    return str(data.get("username", "")), str(data.get("password", ""))
