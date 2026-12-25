from __future__ import annotations

import json
import secrets
import sqlite3

from alembic import command
from alembic.config import Config

from app.core.config import settings
from app.main import _upgrade_database_sync


def test_migration_upgrades_unversioned_installation_and_removes_obsolete_scope(
    tmp_path, monkeypatch
):
    path = tmp_path / "legacy.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    # The migration role is this same file. A test that migrates must not inherit the
    # ambient MIGRATION_DATABASE_URL: in the postgres job it is the Postgres test database,
    # so alembic migrated that one and this file stayed empty.
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    command.upgrade(Config("alembic.ini"), "bec6d3a1cd21")
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO users (username,password_hash,sector,created_at) VALUES ('site-admin','hash','both','2026-01-01')"
        )
        db.execute(
            "INSERT INTO users (username,password_hash,sector,created_at) VALUES ('retired-account','hash','obsolete','2026-01-01')"
        )
        db.execute(
            "INSERT INTO cameras (name,source_type,source_uri,profile,enabled_classes,is_active,created_at) VALUES ('Gate','rtsp','rtsp://192.168.10.20/live','construction',?,1,'2026-01-01')",
            (json.dumps(["helmet", "unknown"]),),
        )
        db.execute(
            "INSERT INTO cameras (name,source_type,source_uri,profile,enabled_classes,is_active,created_at) VALUES ('Retired','file','old','obsolete','[]',1,'2026-01-01')"
        )
        for camera_id, name in [(1, "NO-Hardhat"), (1, "Unsupported"), (2, "Unsupported")]:
            db.execute(
                "INSERT INTO violations(camera_id,violation_type,confidence,timestamp) VALUES (?,?,.9,'2026-01-01')",
                (camera_id, name),
            )
        db.execute(
            "INSERT INTO alert_log(violation_id,handler_type,sent_at,success) VALUES (3,'db','2026-01-01',1)"
        )
        db.execute("DROP TABLE alembic_version")
    _upgrade_database_sync()
    # The upgrade is repeatable without resetting users/roles or data.
    _upgrade_database_sync()
    with sqlite3.connect(path) as db:
        # Whatever head the chain has now: pinning the revision here only meant the test
        # broke every time a migration was added after it.
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == head
        assert db.execute(
            "SELECT username,role,is_active,must_change_password,token_version FROM users ORDER BY id"
        ).fetchall() == [
            ("site-admin", "platform_admin", 1, 1, 1),
            ("retired-account", "viewer", 0, 1, 1),
        ]
        assert db.execute("SELECT name,enabled_classes,is_active FROM cameras").fetchall() == [
            ("Gate", '["helmet"]', 0)
        ]
        assert db.execute("SELECT violation_type FROM violations").fetchall() == [("NO-Hardhat",)]
        assert db.execute("SELECT COUNT(*) FROM alert_log").fetchone()[0] == 0
        assert "profile" not in {row[1] for row in db.execute("PRAGMA table_info(cameras)")}
        assert "sector" not in {row[1] for row in db.execute("PRAGMA table_info(users)")}
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT name FROM sqlite_master WHERE name='sites'").fetchone()


def test_existing_operator_becomes_a_supervisor_without_losing_the_admin(tmp_path, monkeypatch):
    path = tmp_path / "security.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    command.upgrade(Config("alembic.ini"), "20261012sec")
    with sqlite3.connect(path) as db:
        for name, role in [("admin", "admin"), ("shift-lead", "operator")]:
            db.execute(
                "INSERT INTO users(username,password_hash,sector,role,created_at) VALUES (?,'hash','construction',?,'2026-01-01')",
                (name, role),
            )
    _upgrade_database_sync()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT role FROM users ORDER BY id").fetchall() == [
            ("platform_admin",),
            ("site_supervisor",),
        ]


def test_typed_source_migration_is_additive_and_preserves_existing_streams(tmp_path, monkeypatch):
    path = tmp_path / "typed.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    monkeypatch.setattr(settings, "MIGRATION_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    monkeypatch.setattr(settings, "CAMERA_CREDENTIAL_KEY", secrets.token_urlsafe(32))
    config = Config("alembic.ini")
    command.upgrade(config, "20261024ind")
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO sites(name,kind,location,created_at) VALUES ('Factory','factory','Cairo','2026-01-01')"
        )
        for uri in [
            "rtsp://user:secret@192.168.10.20/live",
            "rtsps://user:secret@192.168.10.21/live",
        ]:
            db.execute(
                "INSERT INTO cameras(name,source_type,source_uri,enabled_classes,is_active,created_at,site_id) VALUES ('Gate','rtsp',?,'[\"helmet\"]',1,'2026-01-01',1)",
                (uri,),
            )
        db.execute(
            "INSERT INTO violations(camera_id,violation_type,confidence,timestamp) VALUES (1,'NO-Hardhat',.9,'2026-01-01')"
        )
        before = db.execute(
            "SELECT id,name,source_uri,enabled_classes,is_active,site_id FROM cameras ORDER BY id"
        ).fetchall()
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    with sqlite3.connect(path) as db:
        # Everything about the row is preserved except the credential, which moved out
        # of the URI into the encrypted column (that is the point of the last upgrade).
        after = db.execute(
            "SELECT id,name,source_uri,enabled_classes,is_active,site_id FROM cameras ORDER BY id"
        ).fetchall()
        assert [row[:2] + row[3:] for row in after] == [row[:2] + row[3:] for row in before]
        assert [row[2] for row in after] == [
            "rtsp://192.168.10.20/live",
            "rtsps://192.168.10.21/live",
        ]
        encrypted = [
            row[0]
            for row in db.execute(
                "SELECT source_credentials_enc FROM cameras ORDER BY id"
            ).fetchall()
        ]
        assert all(value and "secret" not in value for value in encrypted)
        assert db.execute(
            "SELECT source_type,auth_mode,device_index,onvif_device_uri,last_error FROM cameras ORDER BY id"
        ).fetchall() == [("rtsp", "basic", None, None, None), ("rtsps", "basic", None, None, None)]
        assert db.execute("SELECT violation_type FROM violations").fetchall() == [("NO-Hardhat",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
