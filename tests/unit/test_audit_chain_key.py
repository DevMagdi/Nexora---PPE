"""The trail is never sealed with a borrowed session secret outside dev.

The configuration refuses to start without AUDIT_CHAIN_KEY, and this is the same rule where the
key is used. A validator that refuses while the function that does the work still falls back to
JWT_SECRET is a guard with a hole in it: the fallback is the rotation trap, and it would only
show up as a trail that stops verifying.
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.db import audit


def _entry(**overrides):
    values = {
        "action": "auth.login",
        "actor_user_id": 1,
        "target_type": "user",
        "target_id": "1",
        "ip_hash": None,
        "details": {},
        "prev_hash": None,
    }
    values.update(overrides)
    return audit._entry_hash(**values)


def test_outside_dev_a_missing_chain_key_is_an_error_not_a_fallback(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "prod")
    monkeypatch.setattr(settings, "AUDIT_CHAIN_KEY", "")
    monkeypatch.setattr(settings, "JWT_SECRET", "a-real-session-secret-0123456789abcdef")

    with pytest.raises(RuntimeError) as raised:
        _entry()

    message = str(raised.value)
    assert "AUDIT_CHAIN_KEY" in message
    # It says why the session secret is not a substitute.
    assert "rotating that secret" in message


def test_dev_keeps_the_fallback_so_a_trial_install_seals(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "dev")
    monkeypatch.setattr(settings, "AUDIT_CHAIN_KEY", "")
    monkeypatch.setattr(settings, "JWT_SECRET", "a-real-session-secret-0123456789abcdef")

    assert _entry()


def test_its_own_key_is_used_when_it_is_set(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "prod")
    monkeypatch.setattr(settings, "AUDIT_CHAIN_KEY", "chain-key-0123456789abcdef")
    monkeypatch.setattr(settings, "JWT_SECRET", "a-real-session-secret-0123456789abcdef")

    with_chain_key = _entry()
    monkeypatch.setattr(settings, "AUDIT_CHAIN_KEY", "another-chain-key-0123456789")
    assert _entry() != with_chain_key


async def test_the_verifier_reports_could_not_verify_instead_of_blaming_the_trail(
    monkeypatch, capsys
):
    """Exit 1 means the trail is not intact. A missing key is not that, and must not read as it."""
    from scripts import verify_audit_chain as script

    async def cannot_verify(_session):
        raise RuntimeError("AUDIT_CHAIN_KEY is not set, and this installation is not in dev")

    monkeypatch.setattr(script, "verify_audit_chain", cannot_verify)

    assert await script.main() == 2

    stderr = capsys.readouterr().err
    assert "could not verify" in stderr
    assert "AUDIT_CHAIN_KEY" in stderr
    assert "BROKEN" not in stderr
