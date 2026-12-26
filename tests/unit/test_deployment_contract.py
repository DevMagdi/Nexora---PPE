from __future__ import annotations

from pathlib import Path

import yaml
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

import scripts.setup_onprem as installer
from app.core.config import Settings
from app.core.model_policy import MODEL_FILENAME

ROOT = Path(__file__).resolve().parents[2]


def test_deployment_mounts_fail_closed_without_creating_a_fake_checkpoint_directory():
    for filename in ("docker-compose.yml", "docker-compose.dev.yml"):
        compose = yaml.safe_load((ROOT / filename).read_text())
        app = compose["services"]["app"]
        assert app["environment"]["PPE_MODEL_PATH"] == f"/app/Model/{MODEL_FILENAME}"
        assert app["environment"]["DETECTION_CONFIDENCE"] == "0.50"
        weights = [
            item
            for item in app["volumes"]
            if isinstance(item, dict) and item["target"].endswith(".pt")
        ]
        assert len(weights) == 1
        assert weights[0]["source"] == f"./Model/{MODEL_FILENAME}"
        assert weights[0]["read_only"] is True
        assert weights[0]["bind"]["create_host_path"] is False
    production = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    assert "ports" not in production["services"]["app"]
    assert "ports" not in production["services"]["db"]
    assert production["networks"]["data"]["internal"]
    assert production["networks"]["edge"]["internal"]


def test_the_app_container_is_probed_for_readiness_not_just_liveness():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    healthcheck = compose["services"]["app"].get("healthcheck")

    assert healthcheck is not None, "a deployed container needs a healthcheck"
    probe = " ".join(healthcheck["test"])
    # /health only proves the process answers; /ready asks the database and the workers.
    assert "/api/v1/ready" in probe
    assert healthcheck["retries"] >= 2
    # model load plus migrations at a client site can take a while on first boot
    assert healthcheck.get("start_period")


def test_real_environment_template_generates_a_valid_industrial_configuration(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(installer, "ROOT", tmp_path)
    monkeypatch.setattr(installer, "ENV_EXAMPLE", ROOT / ".env.example")
    monkeypatch.setattr(installer, "ENV_FILE", tmp_path / ".env")
    installer.setup(
        "nexora.site.lan",
        ["rtsp://192.168.10."],
        "0.0.0.0",
        telegram_bot_token="123456:AAH-test-token",
        telegram_chat_id="-1001234567890",
    )
    config = Settings(_env_file=tmp_path / ".env")
    assert config.APP_ENV == "prod"
    assert config.PPE_MODEL_PATH == f"Model/{MODEL_FILENAME}"
    assert config.DETECTION_CONFIDENCE == 0.50
    assert config.UPLOADS_DIR.startswith(config.ALLOWED_VIDEO_DIR + "/")
    assert config.RTSP_OPEN_TIMEOUT_SECONDS == 10
    assert config.RTSP_READ_TIMEOUT_SECONDS == 5
    assert config.cors_origins == ["https://nexora.site.lan"]
    assert config.allowed_hosts == ["nexora.site.lan"]


def test_the_compose_install_runs_on_the_compose_database(tmp_path, monkeypatch):
    """The installer's .env must not send the container to a file of its own.

    .env is interpolated into docker-compose.yml's `${DATABASE_URL:-...}` default, and the
    `environment:` block wins over `env_file:`, so the template's SQLite URL put the app on
    `./ppe_detection.db` inside its own writable layer: the database the migration wrote was
    deleted with the container that wrote it, and the deployed stage's schema check - a second
    `docker run --rm` - found an empty database and reported every table missing.
    """
    monkeypatch.setattr(installer, "ROOT", tmp_path)
    monkeypatch.setattr(installer, "ENV_EXAMPLE", ROOT / ".env.example")
    monkeypatch.setattr(installer, "ENV_FILE", tmp_path / ".env")
    app_password = "NexoraApp%#@Pass-2026!"
    migrate_password = "NexoraMigrate%#@Pass-2026!"
    generated_passwords = iter(("Bootstrap%#@Pass-2026!", migrate_password, app_password))
    monkeypatch.setattr(installer, "_password", lambda length=32: next(generated_passwords))
    installer.setup(
        "nexora.site.lan",
        ["rtsp://192.168.10."],
        "0.0.0.0",
        telegram_bot_token="123456:AAH-test-token",
        telegram_chat_id="-1001234567890",
    )

    env = dotenv_values(tmp_path / ".env")
    # The generated file, read as a file. Reading it through Settings also reads the process
    # environment, and the postgres job exports DATABASE_URL, so the assertion would have been
    # about the test's own database instead of about what the installer writes.
    written = make_url(env["DATABASE_URL"])
    assert written.get_backend_name() == "postgresql"
    # Exactly the URL compose resolves when .env does not override it: same role, same
    # password, same host and database the compose service default names.
    # Two roles: the serving URL is nexora_app, and the migrations get their own URL. The
    # compose database default is the single-role shape an existing .env still resolves to.
    # The test was stale, not the URL: the installer now writes the serving role, and the
    # password in the file is percent-encoded because the generated one contains % ( ) # and $.
    assert written.username == "nexora_app"
    assert env["NEXORA_APP_PASSWORD"] == app_password
    assert written.password == app_password
    assert written.database == env["POSTGRES_DB"]
    migrated = make_url(env["MIGRATION_DATABASE_URL"])
    assert migrated.username == "nexora_migrate"
    assert env["NEXORA_MIGRATE_PASSWORD"] == migrate_password
    assert migrated.password == migrate_password

    # And Settings agrees when nothing in the environment overrides the file, which is what a
    # site gets.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    assert make_url(Settings(_env_file=tmp_path / ".env").DATABASE_URL).database == (
        written.database
    )

    default = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["app"][
        "environment"
    ]["DATABASE_URL"]
    assert default.startswith("${DATABASE_URL:-postgresql+asyncpg://")
    assert "@db:5432/" in default
    for name in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
        assert f"${{{name}:" in default


def test_the_deployed_schema_check_reads_the_database_the_migration_wrote():
    """One container migrates and checks, and the check reads the migration role's URL.

    The stage used two `docker run --rm` calls and the check read settings.DATABASE_URL. Those
    two facts together let a passing migration be reported as a missing schema, and a split
    serving/migration role would have done the same on a shared database.
    """
    pipeline = (ROOT / "scripts" / "ci.sh").read_text()
    stage = pipeline.split("stage_deployed()", 1)[1].split("stage_serving()", 1)[0]

    assert "from app.db.session import migration_database_url" in stage
    assert "migration_url = migration_database_url()" in stage
    assert "wrote = await _tables(migration_url)" in stage
    # The migration and the check are the same process, so a database that lives in the
    # container's filesystem cannot be written by one and read by the other.
    assert stage.count("docker run --rm") == 1, "migration and check must share one container"
    assert stage.index("await upgrade_database()") < stage.index(
        "wrote = await _tables(migration_url)"
    )
    # The count comes with the database it belongs to, so a wrong database is visible.
    assert "schema: the migration wrote" in stage
    assert "tables present:" not in stage


def test_ci_has_backend_and_real_browser_gates_without_deployment_weights():
    """The gates live in scripts/ci.sh and the workflow only calls the stages.

    Both files are read: a job that stops calling its stage fails here, and so does a gate
    deleted from the script. The workflow used to restate every command, which is how the two
    copies drifted apart.
    """
    workflow = yaml.safe_load((ROOT / ".github/workflows/industrial-ci.yml").read_text())
    pipeline = (ROOT / "scripts/ci.sh").read_text()

    def runs(job: str) -> str:
        return "\n".join(step.get("run", "") for step in workflow["jobs"][job]["steps"])

    assert "scripts/ci.sh backend" in runs("backend")
    assert "scripts/ci.sh postgres" in runs("postgres")
    assert "scripts/ci.sh frontend" in runs("frontend")
    assert "scripts/ci.sh docker" in runs("docker")
    assert "scripts/ci.sh deployed" in runs("deployed")
    # No command is restated in the workflow: it names stages, not checks.
    assert "pytest" not in runs("backend")
    assert "npm run" not in runs("frontend")

    assert "requirements/test.txt" in pipeline
    assert "--cov-fail-under=75" in pipeline
    assert "npm run build" in pipeline and "npm run test:e2e" in pipeline
    assert "playwright install --with-deps chromium" in pipeline
    assert "ppe_unified_best" not in pipeline  # no download/substitution in CI


def test_http_only_production_install_has_no_dummy_rtsp_or_usb_capability(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "ROOT", tmp_path)
    monkeypatch.setattr(installer, "ENV_EXAMPLE", ROOT / ".env.example")
    monkeypatch.setattr(installer, "ENV_FILE", tmp_path / ".env")
    installer.setup(
        "nexora.site.lan",
        [],
        "0.0.0.0",
        http_prefixes=["http://192.168.10.30:8888/factory"],
        telegram_bot_token="123456:AAH-test-token",
        telegram_chat_id="-1001234567890",
    )
    config = Settings(_env_file=tmp_path / ".env")
    assert not config.rtsp_prefixes
    assert config.http_camera_prefixes == ["http://192.168.10.30:8888/factory"]
    assert not config.ENABLE_USB_SOURCES and not config.ALLOW_LOOPBACK_HTTP_SOURCES
    app = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["app"]
    assert app["environment"]["ENABLE_USB_SOURCES"] == "false"
    assert app["environment"]["ALLOW_LOOPBACK_HTTP_SOURCES"] == "false"
