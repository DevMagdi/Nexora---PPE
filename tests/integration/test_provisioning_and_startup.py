from __future__ import annotations

import argparse
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app import cli, model_check
from app.core.auth import verify_password
from app.core.config import settings
from app.core.model_policy import MODEL_POLICY_STATEMENT
from app.core.roles import PLATFORM_ADMIN, ROLES, requires_site
from app.db.models import AuditLog, Site, User
from app.db.repository import ensure_bootstrap_user


@pytest.fixture
def local_alert_channel(monkeypatch):
    """A real alert channel on a real socket, for the tests that boot the whole application.

    The application refuses to start when it cannot alert anybody, which is the behaviour we
    want in a plant. A test stack still has to give it a channel: this runs a small HTTP server
    on loopback and points the webhook channel at it, so startup exercises the real code path
    rather than a patched check.
    """
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - the stdlib name
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            try:
                received.append(json.loads(body or b"{}"))
            except ValueError:
                received.append({"raw": body.decode("utf-8", "replace")})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, *args):  # keep the test output clean
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/alert"
    monkeypatch.setattr(settings, "WEBHOOK_URL", url)
    try:
        yield {"url": url, "received": received}
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
async def provisioning_db(db_session, monkeypatch):
    import app.db.session as database

    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", factory)
    monkeypatch.setattr(cli, "AsyncSessionLocal", factory)
    return db_session


async def test_cli_can_recover_an_installation_without_a_usable_admin(provisioning_db):
    db = provisioning_db
    viewer = User(username="old.viewer", password_hash="unusable", role="viewer", is_active=False)
    db.add(viewer)
    await db.commit()
    user_id, password = await _new_user(db, "  Site.Admin  ", "platform_admin")
    user = await db.get(User, user_id)
    assert user.username == "site.admin"
    assert user.role == "platform_admin" and user.is_active and user.must_change_password
    assert verify_password(password, user.password_hash)
    assert user.password_hash != password
    audit = (await db.execute(select(AuditLog))).scalar_one()
    assert audit.action == "user.created_from_cli"
    assert audit.details == {"role": "platform_admin"}
    assert password not in str(audit.details)


@pytest.mark.parametrize(
    ("name", "role"), [("ab", "viewer"), ("bad/name", "viewer"), ("valid.name", "obsolete")]
)
async def test_cli_rejects_invalid_names_or_out_of_scope_roles(provisioning_db, name, role):
    with pytest.raises(ValueError):
        await cli._create_user(name, role)
    assert (await provisioning_db.execute(select(func.count(User.id)))).scalar_one() == 0


async def _new_user(db, name: str, role: str):
    """Create an account through the CLI with the scope its role needs.

    A viewer, a supervisor or an HSE officer cannot exist without a site since the permission
    model landed, so the helper makes one and passes it.
    """
    from app.core.roles import requires_site
    from app.db.models import Site

    site_id = None
    if requires_site(role):
        site = Site(name=f"{name} plant", kind="factory")
        db.add(site)
        await db.commit()
        await db.refresh(site)
        site_id = site.id
    return await cli._create_user(name, role, site_id=site_id)


async def test_cli_rejects_duplicate_casefolded_username(provisioning_db):
    db = provisioning_db
    await _new_user(db, "shift.viewer", "viewer")
    with pytest.raises(ValueError, match="already exists"):
        await _new_user(db, "SHIFT.VIEWER", "site_supervisor")


async def test_cli_reset_rotates_credentials_revokes_sessions_and_clears_lockout(provisioning_db):
    db = provisioning_db
    user_id, old = await _new_user(db, "shift.viewer", "viewer")
    user = await db.get(User, user_id)
    user.failed_login_attempts = 4
    user.must_change_password = False
    await db.commit()
    new = await cli._reset_password("SHIFT.VIEWER")
    await db.refresh(user)
    assert old != new
    assert verify_password(new, user.password_hash)
    assert not verify_password(old, user.password_hash)
    assert user.token_version == 1 and user.must_change_password
    assert user.failed_login_attempts == 0 and user.locked_until is None
    assert user.last_failed_login_at is None


async def test_cli_protects_the_last_admin_then_allows_disable_with_replacement(provisioning_db):
    db = provisioning_db
    first_id, _ = await _new_user(db, "first.admin", "platform_admin")
    with pytest.raises(ValueError, match="last active administrator"):
        await cli._disable_user("first.admin")
    await _new_user(db, "backup.admin", "platform_admin")
    await cli._disable_user("FIRST.ADMIN")
    first = await db.get(User, first_id)
    await db.refresh(first)
    assert not first.is_active and first.token_version == 1


@pytest.mark.parametrize("operation", [cli._reset_password, cli._disable_user])
async def test_cli_missing_user_is_actionable(provisioning_db, operation):
    with pytest.raises(ValueError, match="User not found"):
        await operation("does.not.exist")


async def test_cli_listing_never_exposes_password_hashes(provisioning_db, capsys):
    db = provisioning_db
    _, password = await _new_user(db, "shift.viewer", "viewer")
    await cli._list_users()
    output = capsys.readouterr().out
    assert "shift.viewer" in output and "role=viewer" in output
    assert "must_change_password=True" in output
    assert password not in output and "pbkdf2" not in output


async def test_bootstrap_only_runs_for_a_completely_empty_user_table(provisioning_db):
    db = provisioning_db
    await ensure_bootstrap_user("site.admin", "SecureBootstrap!2026")
    admin = (await db.execute(select(User))).scalar_one()
    # The catalogue's own name: "admin" is a legacy alias the CHECK constraint no longer
    # accepts, and the account this creates must be one the rest of the product recognises.
    assert admin.role == PLATFORM_ADMIN and admin.must_change_password and admin.is_active
    await ensure_bootstrap_user("renamed.admin", "SecureBootstrap!2026")
    assert (await db.execute(select(func.count(User.id)))).scalar_one() == 1
    # Never silently re-enable old credentials; recovery is an explicit local CLI operation.
    admin.is_active = False
    await db.commit()
    await ensure_bootstrap_user("renamed.admin", "SecureBootstrap!2026")
    assert (await db.execute(select(func.count(User.id)))).scalar_one() == 1
    await db.refresh(admin)
    assert not admin.is_active


async def test_real_lifespan_shares_one_detector_and_stops_manager_cleanly(
    provisioning_db, serving_engine, monkeypatch, tmp_path, local_alert_channel
):
    import app.main as main

    detector = MagicMock()
    detector.detect.return_value = []
    factory = MagicMock(return_value=detector)
    monkeypatch.setattr("app.core.detector.PPEDetector", factory)
    monkeypatch.setattr(main, "upgrade_database", AsyncMock())
    monkeypatch.setattr(main, "init_db", AsyncMock())
    monkeypatch.setattr(settings, "FRAMES_DIR", str(tmp_path / "frames"))
    application = main.create_app()
    async with main.lifespan(application):
        assert application.state.detector is detector
        assert application.state.camera_manager.detector is detector
        assert application.state.camera_manager._cleanup_task is not None
        assert not application.state.camera_manager._cleanup_task.done()
        factory.assert_called_once_with()
        main.upgrade_database.assert_awaited_once()
        main.init_db.assert_awaited_once()
        assert (await provisioning_db.execute(select(func.count(User.id)))).scalar_one() == 1
    assert application.state.camera_manager._cleanup_task is None
    assert application.state.camera_manager._entries == {}


async def test_missing_checkpoint_stops_real_lifespan_before_database_mutation(
    provisioning_db, monkeypatch, tmp_path, local_alert_channel
):
    import app.main as main

    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(tmp_path / "ppe.pt"))
    upgrade = AsyncMock()
    monkeypatch.setattr(main, "upgrade_database", upgrade)
    with pytest.raises(FileNotFoundError, match="no fallback"):
        async with main.lifespan(main.create_app()):
            pytest.fail("Missing approved weights must never reach ready state")
    upgrade.assert_not_awaited()
    assert (await provisioning_db.execute(select(func.count(User.id)))).scalar_one() == 0


def test_preflight_fails_clearly_without_creating_or_downloading_weights(
    monkeypatch, tmp_path, capsys
):
    path = tmp_path / "ppe.pt"
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(path))
    monkeypatch.setattr("sys.argv", ["app.model_check", "--smoke"])
    assert model_check.main() == 1
    error = capsys.readouterr().err
    assert "Preflight failed" in error and "ppe.pt" in error
    assert "no fallback" in error and not path.exists()


@pytest.mark.parametrize("command", ["create-user", "reset-password", "disable-user", "list-users"])
async def test_cli_command_dispatches_and_displays_secrets_only_when_issuing(
    monkeypatch, capsys, command
):
    prepare = AsyncMock()
    monkeypatch.setattr(cli, "_prepare_database", prepare)
    monkeypatch.setattr(cli, "_create_user", AsyncMock(return_value=(7, "OnceOnly!2026")))
    monkeypatch.setattr(cli, "_reset_password", AsyncMock(return_value="OnceOnly!2026"))
    monkeypatch.setattr(cli, "_disable_user", AsyncMock())
    monkeypatch.setattr(cli, "_list_users", AsyncMock())
    args = argparse.Namespace(command=command, username="site.viewer", role="viewer", site_id=None)
    assert await cli._run(args) == 0
    prepare.assert_awaited_once()
    output = capsys.readouterr().out
    assert ("OnceOnly!2026" in output) is (command in {"create-user", "reset-password"})


@pytest.mark.parametrize(
    "value",
    [
        "Model/ppe_unified_best.pt",
        "Model/unified/ppe.pt",
        "ppe_unified_best.pt",
        "/opt/weights/PPE_UNIFIED.pt",
    ],
)
async def test_real_lifespan_rejects_unified_weights_before_touching_the_database(
    provisioning_db, monkeypatch, value, local_alert_channel
):
    """Boot fails on unified names; only Model/ppe.pt may start."""
    import app.main as main

    monkeypatch.setattr(settings, "PPE_MODEL_PATH", value)
    upgrade = AsyncMock()
    monkeypatch.setattr(main, "upgrade_database", upgrade)
    with pytest.raises(ValueError, match="containing .unified. is refused") as error:
        async with main.lifespan(main.create_app()):
            pytest.fail("Unified weights must never reach ready state")
    assert str(error.value) == MODEL_POLICY_STATEMENT
    upgrade.assert_not_awaited()
    assert (await provisioning_db.execute(select(func.count(User.id)))).scalar_one() == 0


async def test_real_lifespan_accepts_the_approved_ppe_checkpoint(
    provisioning_db, serving_engine, monkeypatch, tmp_path, local_alert_channel
):
    import app.main as main

    approved = tmp_path / "ppe.pt"
    approved.write_bytes(b"approved-fixture")
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(approved))
    monkeypatch.setattr(settings, "PPE_MODEL_SHA256", "")

    detector = MagicMock()
    detector.detect.return_value = []
    factory = MagicMock(return_value=detector)
    monkeypatch.setattr("app.core.detector.PPEDetector", factory)
    monkeypatch.setattr(main, "upgrade_database", AsyncMock())
    monkeypatch.setattr(main, "init_db", AsyncMock())
    monkeypatch.setattr(settings, "FRAMES_DIR", str(tmp_path / "frames"))

    async with main.lifespan(main.create_app()) as _:
        factory.assert_called_once_with()
    # The real resolver accepts the approved name and resolves the file.
    from app.core.model_policy import validate_model_path

    assert validate_model_path(str(approved)).name == "ppe.pt"


def test_preflight_rejects_unified_weights_with_the_explicit_message(monkeypatch, capsys):
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", "Model/ppe_unified_best.pt")
    monkeypatch.setattr("sys.argv", ["app.model_check"])
    assert model_check.main() == 1
    error = capsys.readouterr().err
    assert MODEL_POLICY_STATEMENT in error


def test_preflight_accepts_only_the_ppe_pt_name(monkeypatch, capsys, tmp_path):
    # Point at a directory that is empty by construction: a provisioned installation
    # does have Model/ppe.pt on disk, and this test must not depend on the checkout.
    monkeypatch.setattr(settings, "PPE_MODEL_PATH", str(tmp_path / "Model" / "ppe.pt"))
    monkeypatch.setattr("sys.argv", ["app.model_check"])
    assert model_check.main() == 1  # weights are absent, but the name policy passes
    error = capsys.readouterr().err
    assert "Required industrial weights are missing" in error
    assert "Model/ppe.pt" in error
    assert "is refused" not in error


def test_the_cli_role_choices_are_the_catalogue_not_a_second_list():
    """A literal here is how the command came to offer three of the six roles.

    Reading the choices back off the parser proves the command cannot fall behind the
    catalogue again: a role added to roles.py is offered by the CLI in the same commit.
    """
    create = next(
        action
        for action in cli._parser()._subparsers._group_actions[0].choices["create-user"]._actions
        if "--role" in action.option_strings
    )
    assert tuple(create.choices) == ROLES


@pytest.mark.parametrize("role", ROLES)
async def test_every_catalogue_role_can_be_provisioned_from_the_cli(provisioning_db, role):
    """Each role the server and the API have is an account the CLI can actually issue."""
    db = provisioning_db
    site = Site(name="مصنع المنطقة الصناعية", kind="factory", location="الجيزة")
    db.add(site)
    await db.commit()
    await db.refresh(site)

    user_id, password = await cli._create_user(
        f"cli.{role}", role, site.id if requires_site(role) else None
    )
    user = await db.get(User, user_id)
    assert user.role == role
    assert user.is_active and user.must_change_password
    assert verify_password(password, user.password_hash)
    assert user.site_id == (site.id if requires_site(role) else None)


async def test_a_site_confined_role_is_refused_without_a_site(provisioning_db):
    """The API refuses it; the CLI must not be the way around that rule."""
    with pytest.raises(ValueError, match="must be confined to one site"):
        await cli._create_user("cli.contractor", "contractor_user", None)
    assert (await provisioning_db.execute(select(func.count(User.id)))).scalar_one() == 0


async def test_a_site_that_does_not_exist_is_refused(provisioning_db):
    with pytest.raises(ValueError, match="Site 999 not found"):
        await cli._create_user("cli.contractor", "contractor_user", 999)


async def test_a_different_bootstrap_name_on_a_populated_install_is_reported_not_silent(
    db_session, caplog
):
    """No second administrator is minted, and the starter says why instead of returning quietly.

    The rule that the bootstrap only runs for a completely empty table is deliberate: changing
    BOOTSTRAP_USERNAME on a live site must not add an administrator. What was missing is the
    sentence - a starter configured with a name the database does not hold came up with no
    account it knows and nothing in the log.
    """
    await ensure_bootstrap_user("site.admin", "SecureBootstrap!2026")
    caplog.clear()

    await ensure_bootstrap_user("renamed.admin", "SecureBootstrap!2026")

    assert (await db_session.execute(select(func.count(User.id)))).scalar_one() == 1
    messages = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert any(
        "renamed.admin" in message and "already has users" in message for message in messages
    ), messages


async def test_a_normal_restart_of_a_populated_install_does_not_warn(db_session, caplog):
    """The skip is only worth a warning when the configured name is missing from the table."""
    await ensure_bootstrap_user("site.admin", "SecureBootstrap!2026")
    caplog.clear()

    await ensure_bootstrap_user("site.admin", "SecureBootstrap!2026")

    assert (await db_session.execute(select(func.count(User.id)))).scalar_one() == 1
    messages = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert not [message for message in messages if "Bootstrap check skipped" in message]
