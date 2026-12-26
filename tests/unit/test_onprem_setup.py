from __future__ import annotations

import base64
import io
import stat

import pytest
from dotenv import dotenv_values

import scripts.setup_onprem as setup_onprem


def test_setup_writes_literal_secrets_to_a_private_environment_file(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    env_file = root / ".env"
    env_example = root / ".env.example"
    env_example.write_text(
        "APP_ENV=dev\nCORS_ORIGINS=http://localhost:5173\nALLOWED_HOSTS=*\n"
        "TRUSTED_PROXIES=\nJWT_SECRET=\nBOOTSTRAP_PASSWORD=\n"
        "ALLOWED_RTSP_PREFIXES=\nALLOWED_VIDEO_DIR=\nBACKUP_ENCRYPTION_KEY=\nBACKUP_DIR=backups\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(setup_onprem, "ROOT", root)
    monkeypatch.setattr(setup_onprem, "ENV_FILE", env_file)
    monkeypatch.setattr(setup_onprem, "ENV_EXAMPLE", env_example)
    monkeypatch.setattr(setup_onprem, "_password", lambda: "T3st$#'PassExample")

    password = setup_onprem.setup(
        "Nexora.Customer.LAN.",
        ["rtsp://192.168.10."],
        "127.0.0.1",
        telegram_bot_token="123456:AAH-test-token",
        telegram_chat_id="-1001234567890",
    )

    values = dotenv_values(env_file)
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert values["APP_ENV"] == "prod"
    assert values["CORS_ORIGINS"] == "https://nexora.customer.lan"
    assert values["ALLOWED_HOSTS"] == "nexora.customer.lan"
    assert values["TRUSTED_PROXIES"] == "172.30.100.2/32"
    assert values["EDGE_DOCKER_SUBNET"] == "172.30.100.0/24"
    assert values["DATA_DOCKER_SUBNET"] == "172.30.101.0/24"
    assert values["CADDY_CONTAINER_IP"] == "172.30.100.2"
    assert values["APP_EDGE_CONTAINER_IP"] == "172.30.100.3"
    assert values["DB_CONTAINER_IP"] == "172.30.101.2"
    assert values["BOOTSTRAP_PASSWORD"] == password
    # Two roles: the app serves as the non-owner, migrations run as the owner.
    assert values["DATABASE_URL"].startswith("postgresql+asyncpg://nexora_app:")
    assert values["MIGRATION_DATABASE_URL"].startswith("postgresql+asyncpg://nexora_migrate:")
    assert values["NEXORA_APP_PASSWORD"]
    assert values["NEXORA_MIGRATE_PASSWORD"]
    # Deterministic metacharacters, then a real round trip: the stub above always produces
    # "#", "'" and "$", so this cannot pass on a run whose password happens to need no encoding.
    from urllib.parse import unquote, urlsplit

    app_url = urlsplit(values["DATABASE_URL"])
    assert app_url.password == "T3st%24%23%27PassExample"
    assert unquote(app_url.password) == values["NEXORA_APP_PASSWORD"]
    assert "#" not in values["DATABASE_URL"].split("@")[0]
    migrate_url = urlsplit(values["MIGRATION_DATABASE_URL"])
    assert unquote(migrate_url.password) == values["NEXORA_MIGRATE_PASSWORD"]
    assert len(base64.urlsafe_b64decode(values["BACKUP_ENCRYPTION_KEY"] + "==")) == 32
    assert values["ALLOWED_RTSP_PREFIXES"] == "rtsp://192.168.10."
    assert values["ALLOWED_VIDEO_DIR"] == "/var/nexora/videos"
    assert values["BACKUP_DIR"] == "/var/nexora/backups"
    assert (root / "videos").is_dir()
    assert stat.S_IMODE((root / "backups").stat().st_mode) == 0o700


def test_setup_will_not_overwrite_existing_environment_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("KEEP=me\n", encoding="utf-8")
    example = tmp_path / ".env.example"
    example.write_text("APP_ENV=dev\n", encoding="utf-8")
    monkeypatch.setattr(setup_onprem, "ROOT", tmp_path)
    monkeypatch.setattr(setup_onprem, "ENV_FILE", env_file)
    monkeypatch.setattr(setup_onprem, "ENV_EXAMPLE", example)

    with pytest.raises(FileExistsError):
        setup_onprem.setup(
            "nexora.example",
            ["rtsp://192.168.10."],
            "0.0.0.0",
            telegram_bot_token="123456:AAH-test-token",
            telegram_chat_id="-1001234567890",
        )

    assert env_file.read_text(encoding="utf-8") == "KEEP=me\n"


@pytest.mark.parametrize(
    ("host", "prefixes", "bind"),
    [
        ("https://nexora.example", ["rtsp://192.168.10."], "0.0.0.0"),
        ("nexora..example", ["rtsp://192.168.10."], "0.0.0.0"),
        ("nexora.example", ["rtsp://192.168.*"], "0.0.0.0"),
        ("nexora.example", ["http://user@192.168.10.5"], "0.0.0.0"),
        ("nexora.example", ["rtsp://192.168.10."], "localhost"),
    ],
)
def test_setup_rejects_unsafe_host_prefix_or_bind_address(host, prefixes, bind):
    with pytest.raises(ValueError):
        setup_onprem.setup(
            host,
            prefixes,
            bind,
            telegram_bot_token="123456:AAH-test-token",
            telegram_chat_id="-1001234567890",
        )


@pytest.mark.parametrize(
    ("edge", "data"),
    [
        ("172.30.100.0/24", "172.30.100.0/25"),
        ("8.8.8.0/24", "172.30.101.0/24"),
        ("172.30.100.0/30", "172.30.101.0/24"),
        ("2001:db8::/64", "172.30.101.0/24"),
    ],
)
def test_setup_rejects_overlapping_public_small_or_non_ipv4_docker_subnets(edge, data):
    with pytest.raises(ValueError):
        setup_onprem._valid_docker_subnets(edge, data)


def test_dotenv_literal_preserves_dollar_hash_and_quote_characters():
    secret = "cash$after#payment'quoted\\path"
    parsed = dotenv_values(stream=io.StringIO(f"TEST={setup_onprem._dotenv_literal(secret)}\n"))
    assert parsed["TEST"] == secret


def _install_root(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    example = root / ".env.example"
    example.write_text(
        "APP_ENV=dev\nTELEGRAM_BOT_TOKEN=\nTELEGRAM_CHAT_ID=\nJWT_SECRET=\n"
        "ALLOWED_HOSTS=\nCORS_ORIGINS=\nTRUSTED_PROXIES=\nALLOWED_VIDEO_DIR=\n"
        "BACKUP_DIR=backups\nBACKUP_ENCRYPTION_KEY=\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(setup_onprem, "ROOT", root)
    monkeypatch.setattr(setup_onprem, "ENV_FILE", root / ".env")
    monkeypatch.setattr(setup_onprem, "ENV_EXAMPLE", example)
    monkeypatch.setattr(setup_onprem, "_password", lambda: "T3st$#'PassExample")
    return root


def test_setup_refuses_to_install_a_production_site_that_cannot_alert_anybody(
    tmp_path, monkeypatch
):
    """The installer writes APP_ENV=prod, and prod refuses to start without a channel.

    Handing over a stack that will not boot is a call-out, so the installer refuses first and
    names the two variables that fix it.
    """
    root = _install_root(tmp_path, monkeypatch)

    with pytest.raises(ValueError) as excinfo:
        setup_onprem.setup("nexora.site.lan", ["rtsp://192.168.10."], "0.0.0.0")

    assert "TELEGRAM_BOT_TOKEN" in str(excinfo.value)
    assert "TELEGRAM_CHAT_ID" in str(excinfo.value)
    assert not (root / ".env").exists()


def test_setup_refuses_half_a_channel_because_the_startup_check_refuses_it(tmp_path, monkeypatch):
    _install_root(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="together"):
        setup_onprem.setup(
            "nexora.site.lan",
            ["rtsp://192.168.10."],
            "0.0.0.0",
            telegram_bot_token="123456:AAH-test-token",
        )


def test_the_installer_writes_the_channel_it_was_given_and_the_config_accepts_it(
    tmp_path, monkeypatch
):
    root = _install_root(tmp_path, monkeypatch)

    setup_onprem.setup(
        "nexora.site.lan",
        ["rtsp://192.168.10."],
        "0.0.0.0",
        telegram_bot_token=" 123456:AAH-test-token ",
        telegram_chat_id=" -1001234567890 ",
    )

    values = dotenv_values(root / ".env")
    # Stripped on the way in: a token with a stray space is the defect the startup check rejects.
    assert values["TELEGRAM_BOT_TOKEN"] == "123456:AAH-test-token"
    assert values["TELEGRAM_CHAT_ID"] == "-1001234567890"


def test_an_installer_run_without_a_channel_can_only_proceed_when_it_says_so(tmp_path, monkeypatch):
    root = _install_root(tmp_path, monkeypatch)

    setup_onprem.setup("nexora.site.lan", ["rtsp://192.168.10."], "0.0.0.0", allow_no_channel=True)

    values = dotenv_values(root / ".env")
    assert values["APP_ENV"] == "prod"
    assert not values["TELEGRAM_BOT_TOKEN"]
