"""Time-based one-time passwords, from the standard library.

The second factor for the accounts that can arm a zone, change a vest colour or add a
camera: a six-digit code that changes every thirty seconds, computed from a shared secret
and the clock, checked with the same algorithm every authenticator app implements
(RFC 6238 over RFC 4226).

Written out rather than pulled in, because the arithmetic is twenty lines and the whole
security of the feature is in the details that a dependency would hide: the comparison is
constant-time, the accepted window is one step either side so a slow phone still works,
and a code that was already used is refused even inside that window, so a code read over
someone's shoulder cannot be replayed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import struct
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

SECRET_BYTES = 20  # 160 bits, what RFC 4226 recommends for HMAC-SHA1
STEP_SECONDS = 30
DIGITS = 6
# One step before and one after: phone clocks drift, and a code typed at second 29 is
# still the code the phone showed.
WINDOW_STEPS = 1


def generate_secret() -> str:
    """A new base32 seed, the format every authenticator app accepts."""
    return base64.b32encode(os.urandom(SECRET_BYTES)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    padding = "=" * (-len(cleaned) % 8)
    try:
        raw = base64.b32decode(cleaned + padding, casefold=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Not a base32 TOTP secret") from exc
    if len(raw) < 10:
        raise ValueError("TOTP secret is too short to be safe")
    return raw


def counter_at(at: datetime | None = None) -> int:
    moment = at or datetime.now(UTC)
    return int(moment.timestamp()) // STEP_SECONDS


def code_at(secret: str, at: datetime | None = None) -> str:
    """The six digits an authenticator would show at that moment."""
    counter = counter_at(at)
    digest = hmac.new(_decode_secret(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10**DIGITS)).zfill(DIGITS)


def verify(
    secret: str, code: str, *, at: datetime | None = None, last_counter: int | None = None
) -> int | None:
    """Return the counter a code matches, or None.

    `last_counter` is the counter of the last accepted code. A code from that step or an
    earlier one is refused, which is what stops a replay inside the accepted window.
    """
    submitted = (code or "").strip().replace(" ", "")
    if len(submitted) != DIGITS or not submitted.isdigit():
        return None
    base = counter_at(at)
    matched: int | None = None
    for offset in range(-WINDOW_STEPS, WINDOW_STEPS + 1):
        candidate = base + offset
        expected = code_at(secret, at=datetime.fromtimestamp(candidate * STEP_SECONDS, UTC))
        # No early exit: every candidate is compared, so the timing says nothing about
        # which step was close.
        if hmac.compare_digest(expected, submitted):
            matched = candidate
    if matched is None:
        return None
    if last_counter is not None and matched <= last_counter:
        return None
    return matched


def provisioning_uri(secret: str, account_name: str, issuer: str = "Nexora PPE") -> str:
    """The otpauth:// URI an authenticator app reads from a QR code or by hand."""
    label = quote(f"{issuer}:{account_name}", safe="")
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"


__all__ = [
    "DIGITS",
    "STEP_SECONDS",
    "WINDOW_STEPS",
    "code_at",
    "counter_at",
    "generate_secret",
    "provisioning_uri",
    "verify",
]
