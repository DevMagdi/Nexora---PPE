"""The permission model's migration: names rewritten, scope columns, and the new tables.

An installation upgrading in place must not be locked out by a widened role catalogue, and the
retention default must exist the moment the chain reaches head - an installation with no
retention row would have no answer for how long it keeps evidence.
"""

from __future__ import annotations

import sqlite3

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

PREVIOUS = "20261227chain"


def _config(tmp_path, monkeypatch):
    from app.core.config import settings

    path = tmp_path / "permissions.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", "")
    config = Config("alembic.ini")
    config.set_main_option("script_location", "migrations")
    return config, path


def _seed_old_roles(path) -> None:
    with sqlite3.connect(path) as db:
        for username, role in (
            ("old-admin", "admin"),
            ("old-supervisor", "supervisor"),
            ("old-hse", "hse"),
            ("old-manager", "site_manager"),
            ("old-contractor", "contractor"),
            ("old-viewer", "viewer"),
        ):
            db.execute(
                "INSERT INTO users (username,password_hash,role,is_active,"
                "must_change_password,token_version,failed_login_attempts,created_at)"
                " VALUES (?,?,?,1,0,0,0,'2026-01-01')",
                (username, "hash", role),
            )


def test_the_chain_rewrites_old_role_names_and_lands_the_new_shape(tmp_path, monkeypatch):
    config, path = _config(tmp_path, monkeypatch)
    command.upgrade(config, PREVIOUS)
    _seed_old_roles(path)

    command.upgrade(config, "head")

    head = ScriptDirectory.from_config(config).get_current_head()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == head
        roles = dict(db.execute("SELECT username, role FROM users").fetchall())
        assert roles == {
            "old-admin": "platform_admin",
            "old-supervisor": "site_supervisor",
            "old-hse": "hse_officer",
            "old-manager": "portfolio_owner",
            "old-contractor": "contractor_user",
            "old-viewer": "viewer",
        }
        columns = {row[1] for row in db.execute("PRAGMA table_info(users)").fetchall()}
        assert {"zone", "access_expires_at"} <= columns
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {
            "service_account_tokens",
            "detection_rules",
            "approval_requests",
            "retention_settings",
        } <= tables
        # Three years kept, evidence sealed for seven, as the installation default.
        assert db.execute(
            "SELECT evidence_days, violations_days, evidence_locked_days"
            " FROM retention_settings WHERE site_id IS NULL"
        ).fetchone() == (1095, 1095, 2555)


def test_the_new_roles_are_accepted_and_an_unknown_one_is_refused(tmp_path, monkeypatch):
    config, path = _config(tmp_path, monkeypatch)
    command.upgrade(config, "head")

    with sqlite3.connect(path) as db:
        for role in ("platform_admin", "site_admin", "auditor", "service_account"):
            db.execute(
                "INSERT INTO users (username,password_hash,role,is_active,"
                "must_change_password,token_version,failed_login_attempts,created_at)"
                f" VALUES ('user-{role}','hash','{role}',1,0,0,0,'2026-01-01')"
            )
        try:
            db.execute(
                "INSERT INTO users (username,password_hash,role,is_active,"
                "must_change_password,token_version,failed_login_attempts,created_at)"
                " VALUES ('bad','hash','site_owner',1,0,0,0,'2026-01-01')"
            )
        except sqlite3.IntegrityError:
            refused = True
        else:
            refused = False
    assert refused, "the role constraint accepted a role that is not in the catalogue"


def test_the_migration_runs_again_without_touching_rewritten_rows(tmp_path, monkeypatch):
    config, path = _config(tmp_path, monkeypatch)
    command.upgrade(config, PREVIOUS)
    _seed_old_roles(path)
    command.upgrade(config, "head")

    command.upgrade(config, "head")  # a restart runs the same chain again

    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM users WHERE role = 'admin'").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM retention_settings").fetchone()[0] == 1
