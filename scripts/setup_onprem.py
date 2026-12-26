#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import secrets
import string
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
ENV_EXAMPLE = ROOT / ".env.example"
ENV_FILE = ROOT / ".env"
HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

# Two shapes of installation, and the file this script writes has to fit the one being installed.
# `compose` is the container stack: the API and PostgreSQL reach each other by service name, and
# Caddy's upstream is the `app` service. `venv` is one server with no container runtime: the API
# listens on loopback, PostgreSQL is a local service, and Caddy proxies to that loopback port.
# The install kit documents both; only the second can be executed on a host without Docker.
INSTALL_MODES = ("compose", "venv")
VENV_SITE_ROOT = "/opt/nexora"
VENV_STATE_ROOT = "/var/nexora"
VENV_LOOPBACK = "127.0.0.1"
VENV_API_PORT = 8000

# The installer writes APP_ENV=prod, and the app refuses to start in production when no alert can
# reach a person. So the documented install path must produce a channel, or say out loud that it
# did not: an installer that hands over a stack which will not boot is not a shortcut, it is a
# call-out at a plant.
# Every channel the app can deliver through, and the environment variables that make it one.
# Telegram was the only one this script accepted, so a site that chose a webhook or email had to
# pass --allow-no-alert-channel and hand-edit .env - an escape hatch nobody had written down.
ALERT_CHANNEL_ENV = (
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "WEBHOOK_URL",
    "SLACK_WEBHOOK_URL",
    "SENDER_EMAIL",
    "RECEIVER_EMAIL",
    "SMTP_HOST",
    "EMAIL_PASSWORD",
)
EMAIL_CHANNEL_ENV = ("SENDER_EMAIL", "RECEIVER_EMAIL", "SMTP_HOST", "EMAIL_PASSWORD")
NO_CHANNEL_REFUSAL = (
    "no alert channel: a production install that cannot alert anybody is refused, because a plant "
    "that hears nothing assumes the site is safe. Export one channel before running this script: "
    "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, or WEBHOOK_URL, or SLACK_WEBHOOK_URL, or all four of "
    "SENDER_EMAIL, RECEIVER_EMAIL, SMTP_HOST and EMAIL_PASSWORD (WhatsApp needs its own template "
    "approval first), or pass --allow-no-alert-channel to write the file anyway"
)
NO_CHANNEL_WARNING = (
    "\n"
    "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n"
    "  NO ALERT CHANNEL WAS CONFIGURED.\n"
    "  APP_ENV=prod, so the stack will REFUSE TO START until one is set. No alert can\n"
    "  reach a supervisor, and a plant that hears nothing assumes the site is safe.\n"
    "  Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env, then start the stack.\n"
    "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n"
)


def _password(length: int = 32) -> str:
    groups = (string.ascii_lowercase, string.ascii_uppercase, string.digits, "!@#$%^&*()-_=+")
    alphabet = "".join(groups)
    for _ in range(10):
        chars = [secrets.choice(group) for group in groups]
        chars.extend(secrets.choice(alphabet) for _ in range(length - len(chars)))
        secrets.SystemRandom().shuffle(chars)
        password = "".join(chars)
        if "admin" not in password.casefold():
            return password
    raise RuntimeError("Unable to generate a bootstrap password without the username")


def _valid_host(host: str) -> str:
    value = host.strip().lower().rstrip(".")
    labels = value.split(".")
    if (
        not value
        or len(value) > 253
        or any(
            not label or len(label) > 63 or not HOST_LABEL_RE.fullmatch(label) for label in labels
        )
    ):
        raise ValueError(
            "--host must be a valid DNS name or IPv4 address without a scheme, port, or path"
        )
    return value


def _valid_https_bind_address(address: str) -> str:
    try:
        return str(ipaddress.IPv4Address(address))
    except ipaddress.AddressValueError as exc:
        raise ValueError("--https-bind-address must be an IPv4 address") from exc


def _valid_docker_subnets(
    edge_subnet: str, data_subnet: str
) -> tuple[ipaddress.IPv4Network, ipaddress.IPv4Network]:
    try:
        edge = ipaddress.ip_network(edge_subnet, strict=True)
        data = ipaddress.ip_network(data_subnet, strict=True)
    except ValueError as exc:
        raise ValueError(
            "Docker network subnets must be valid IPv4 CIDRs with aligned network addresses"
        ) from exc
    if not isinstance(edge, ipaddress.IPv4Network) or not isinstance(data, ipaddress.IPv4Network):
        raise ValueError("Docker network subnets must use IPv4")
    if not edge.is_private or not data.is_private or edge.prefixlen > 29 or data.prefixlen > 29:
        raise ValueError(
            "Docker network subnets must be private IPv4 CIDRs with room for service addresses"
        )
    if edge.overlaps(data):
        raise ValueError("The isolated edge and data Docker subnets must not overlap")
    return edge, data


def _valid_prefixes(values: list[str], schemes: set[str] | None = None) -> list[str]:
    schemes = schemes or {"rtsp", "rtsps"}
    result: list[str] = []
    for item in values:
        value = item.strip().rstrip("/")
        parsed = urlsplit(value)
        try:
            port = parsed.port
            if port == 0:
                raise ValueError("camera port cannot be zero")
        except ValueError as exc:
            raise ValueError(f"Invalid camera network prefix: {item!r}") from exc
        if (
            "*" in value
            or parsed.scheme not in schemes
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(f"Invalid camera network prefix: {item!r}")
        result.append(value)
    if not result:
        raise ValueError("At least one actual camera network prefix is required")
    return result


def _recommended_model_sha256() -> str:
    """The pin this repository ships, so an install cannot start on a weight nobody approved.

    Imported rather than copied: a literal here is how a pin survives the day the checkpoint is
    replaced, and the app would then refuse to boot on the new one.
    """
    sys.path.insert(0, str(ROOT))
    from app.core.model_policy import RECOMMENDED_MODEL_SHA256

    return RECOMMENDED_MODEL_SHA256


def _dotenv_literal(value: str) -> str:
    """Quote a generated value so Compose and python-dotenv parse it literally."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _set_env(contents: str, key: str, value: str) -> str:
    lines = contents.splitlines()
    pattern = re.compile(rf"^\s*#?\s*{re.escape(key)}\s*=")
    replacement = f"{key}={value}"
    matches = [index for index, line in enumerate(lines) if pattern.match(line)]
    if matches:
        lines[matches[0]] = replacement
        for index in reversed(matches[1:]):
            lines.pop(index)
    else:
        lines.append(replacement)
    return "\n".join(lines) + "\n"


def setup(
    host: str,
    prefixes: list[str],
    https_bind_address: str,
    edge_subnet: str = "172.30.100.0/24",
    data_subnet: str = "172.30.101.0/24",
    http_prefixes: list[str] | None = None,
    telegram_bot_token: str | None = None,
    telegram_chat_id: str | None = None,
    allow_no_channel: bool = False,
    mode: str = "compose",
    model_sha256: str | None = None,
    site_root: str = VENV_SITE_ROOT,
    state_root: str = VENV_STATE_ROOT,
    https_port: int = 443,
) -> str:
    host = _valid_host(host)
    prefixes = _valid_prefixes(prefixes) if prefixes else []
    http_prefixes = _valid_prefixes(http_prefixes, {"http", "https"}) if http_prefixes else []
    if not prefixes and not http_prefixes:
        raise ValueError("At least one actual camera network prefix is required")
    https_bind_address = _valid_https_bind_address(https_bind_address)
    if mode not in INSTALL_MODES:
        raise ValueError(f"--mode must be one of: {', '.join(INSTALL_MODES)}")
    if not 1 <= https_port <= 65535:
        raise ValueError("--https-port must be between 1 and 65535")
    origin = f"https://{host}" if https_port == 443 else f"https://{host}:{https_port}"
    edge_network, data_network = _valid_docker_subnets(edge_subnet, data_subnet)
    if ENV_FILE.exists():
        raise FileExistsError(
            ".env already exists; back it up and remove it only if you intend to rotate all generated secrets"
        )
    if not ENV_EXAMPLE.is_file():
        raise FileNotFoundError(".env.example is missing")

    # A channel, or a refusal. Half a pair is not a channel either: the startup check tests both
    # halves after stripping, and a token with no chat id alerts nobody.
    token = (telegram_bot_token or "").strip()
    chat_id = (telegram_chat_id or "").strip()
    if bool(token) != bool(chat_id):
        raise ValueError(
            "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set together; half a channel is not a "
            "channel and the startup check refuses it"
        )
    # The other channels arrive as plain environment variables and are written through as given.
    # A half-configured email channel is refused here for the same reason as half a Telegram one.
    channel_values = {name: (os.environ.get(name) or "").strip() for name in ALERT_CHANNEL_ENV}
    email_set = [name for name in EMAIL_CHANNEL_ENV if channel_values[name]]
    if email_set and len(email_set) != len(EMAIL_CHANNEL_ENV):
        missing = [name for name in EMAIL_CHANNEL_ENV if name not in email_set]
        raise ValueError(
            "the email channel needs all four of SENDER_EMAIL, RECEIVER_EMAIL, SMTP_HOST and "
            f"EMAIL_PASSWORD; missing: {', '.join(missing)}"
        )
    other_channel = any(
        channel_values[name] for name in ("WEBHOOK_URL", "SLACK_WEBHOOK_URL")
    ) or bool(email_set)
    if not token and not other_channel and not allow_no_channel:
        raise ValueError(NO_CHANNEL_REFUSAL)

    values = {
        "APP_ENV": "prod",
        "LOG_LEVEL": "INFO",
        "DB_SQL_ECHO": "false",
        "CORS_ORIGINS": origin,
        "ALLOWED_HOSTS": host,
        "JWT_SECRET": secrets.token_urlsafe(48),
        # The audit chain's own key: it survives a JWT_SECRET rotation, and without it the
        # trail is keyed to the session secret (or to a per-process key), so rotating or
        # restarting breaks verification of every row already written.
        "AUDIT_CHAIN_KEY": secrets.token_urlsafe(32),
        "JWT_ALGORITHM": "HS256",
        "ACCESS_TOKEN_EXPIRE_MINUTES": "240",
        "MEDIA_TOKEN_EXPIRE_MINUTES": "10",
        "BOOTSTRAP_USERNAME": "admin",
        "BOOTSTRAP_PASSWORD": _password(),
        "ALLOWED_RTSP_PREFIXES": ",".join(prefixes),
        "ALLOWED_HTTP_CAMERA_PREFIXES": ",".join(http_prefixes),
        "ENABLE_USB_SOURCES": "false",
        "ALLOW_LOOPBACK_HTTP_SOURCES": "false",
        "ALLOWED_VIDEO_DIR": "/var/nexora/videos",
        "UPLOADS_DIR": "/var/nexora/videos/uploads",
        "BACKUP_ENCRYPTION_KEY": secrets.token_urlsafe(32),
        "CAMERA_CREDENTIAL_KEY": secrets.token_urlsafe(32),
        "BACKUP_DIR": "/var/nexora/backups",
        "POSTGRES_USER": "nexora",
        "POSTGRES_DB": "ppe_detection",
        "POSTGRES_PASSWORD": secrets.token_urlsafe(32),
        # Two roles, not one: the app serves as nexora_app (no UPDATE/DELETE on the audit
        # tables) and migrations run as nexora_migrate, which owns them. A single-role install
        # is one where the serving role owns the trail, and the app refuses to start in it.
        "NEXORA_MIGRATE_PASSWORD": _password(),
        "NEXORA_APP_PASSWORD": _password(),
        "NEXORA_HOST": host,
    }
    if mode == "compose":
        values.update(
            {
                # The compose app runs against the compose database. .env is interpolated into
                # docker-compose.yml's `${DATABASE_URL:-...}` default and the `environment:`
                # block wins over `env_file:`, so leaving the template's SQLite URL here put the
                # container on a file inside its own writable layer: the database the migration
                # wrote was deleted with the container that wrote it, and a `docker run --rm`
                # schema check against the image found an empty one.
                "DATABASE_URL": (
                    f"postgresql+asyncpg://nexora_app:{{NEXORA_APP_PASSWORD}}"
                    f"@db:5432/{values['POSTGRES_DB']}"
                ),
                "MIGRATION_DATABASE_URL": (
                    f"postgresql+asyncpg://nexora_migrate:{{NEXORA_MIGRATE_PASSWORD}}"
                    f"@db:5432/{values['POSTGRES_DB']}"
                ),
                # Caddy has a pinned address; Uvicorn and app trust only this proxy.
                "TRUSTED_PROXIES": f"{edge_network.network_address + 2}/32",
                "EDGE_DOCKER_SUBNET": str(edge_network),
                "DATA_DOCKER_SUBNET": str(data_network),
                "CADDY_CONTAINER_IP": str(edge_network.network_address + 2),
                "APP_EDGE_CONTAINER_IP": str(edge_network.network_address + 3),
                "DB_CONTAINER_IP": str(data_network.network_address + 2),
                "NEXORA_UPSTREAM": "app:8000",
                "HTTPS_BIND_ADDRESS": https_bind_address,
            }
        )
    else:
        # One server, no container runtime. The API is reachable only from the host's loopback
        # and Caddy is the only client, so the trusted proxy is that loopback address. PostgreSQL
        # is a local service, and the checkout is at a fixed path so the systemd units and the
        # weight path do not depend on where somebody cloned the repository.
        values.update(
            {
                "TRUSTED_PROXIES": f"{VENV_LOOPBACK}/32",
                "DATABASE_URL": (
                    f"postgresql+asyncpg://nexora_app:{{NEXORA_APP_PASSWORD}}"
                    f"@{VENV_LOOPBACK}:5432/ppe_detection"
                ),
                "MIGRATION_DATABASE_URL": (
                    f"postgresql+asyncpg://nexora_migrate:{{NEXORA_MIGRATE_PASSWORD}}"
                    f"@{VENV_LOOPBACK}:5432/ppe_detection"
                ),
                "PPE_MODEL_PATH": f"{site_root}/Model/ppe.pt",
                "PPE_MODEL_SHA256": model_sha256 or _recommended_model_sha256(),
                "ALLOWED_VIDEO_DIR": f"{state_root}/videos",
                "UPLOADS_DIR": f"{state_root}/videos/uploads",
                "BACKUP_DIR": f"{state_root}/backups",
                "NEXORA_UPSTREAM": f"{VENV_LOOPBACK}:{VENV_API_PORT}",
                # Caddy serves the site on this port; the origin above carries it when it is
                # not 443, because a browser compares the origin including the port.
                "NEXORA_HTTPS_PORT": str(https_port),
            }
        )
    if token:
        values["TELEGRAM_BOT_TOKEN"] = token
        values["TELEGRAM_CHAT_ID"] = chat_id
    for name in ("WEBHOOK_URL", "SLACK_WEBHOOK_URL", *EMAIL_CHANNEL_ENV):
        if channel_values[name]:
            values[name] = channel_values[name]

    # Both modes write the database URL as a literal, never a placeholder the reader has to
    # resolve: the file is 0600 and the installer's other secrets are already in it.
    if mode in {"compose", "venv"}:
        for key in ("DATABASE_URL", "MIGRATION_DATABASE_URL"):
            values[key] = values[key].format(
                POSTGRES_PASSWORD=values["POSTGRES_PASSWORD"],
                # The generated passwords contain @ # % and friends; a raw one breaks the URL.
                NEXORA_APP_PASSWORD=quote(values["NEXORA_APP_PASSWORD"], safe=""),
                NEXORA_MIGRATE_PASSWORD=quote(values["NEXORA_MIGRATE_PASSWORD"], safe=""),
            )

    contents = ENV_EXAMPLE.read_text(encoding="utf-8")
    for key, value in values.items():
        contents = _set_env(contents, key, _dotenv_literal(value))

    file_descriptor = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(file_descriptor, "w", encoding="utf-8") as env_file:
        env_file.write(contents)
        env_file.flush()
        os.fsync(env_file.fileno())
    os.chmod(ENV_FILE, 0o600)
    (ROOT / "videos").mkdir(exist_ok=True)
    (ROOT / "backups").mkdir(mode=0o700, exist_ok=True)
    os.chmod(ROOT / "backups", 0o700)
    return values["BOOTSTRAP_PASSWORD"]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a production .env for one isolated Mantik on-prem installation."
    )
    parser.add_argument(
        "--host", required=True, help="DNS name used by Caddy, e.g. mantik.site.lan"
    )
    parser.add_argument(
        "--rtsp-prefix",
        action="append",
        default=[],
        help="Recommended RTSP/RTSPS origin or host prefix; repeat per trusted camera network",
    )
    parser.add_argument(
        "--http-prefix",
        action="append",
        default=[],
        help="Explicit HTTP(S) camera/relay origin and path root; repeat per trusted source",
    )
    parser.add_argument(
        "--https-bind-address",
        default="0.0.0.0",
        help="Host interface used for HTTPS (default: all interfaces; restrict with the site firewall)",
    )
    parser.add_argument(
        "--edge-subnet",
        default="172.30.100.0/24",
        help="Private Docker subnet for Caddy and the API; choose a non-overlapping range",
    )
    parser.add_argument(
        "--data-subnet",
        default="172.30.101.0/24",
        help="Private Docker subnet for the API and PostgreSQL; choose a non-overlapping range",
    )
    parser.add_argument(
        "--allow-no-alert-channel",
        action="store_true",
        help=(
            "Write the file without an alert channel. The stack will refuse to start until one is "
            "set; only use this to stage an installation whose channels are added before first boot"
        ),
    )
    parser.add_argument(
        "--mode",
        choices=INSTALL_MODES,
        default="compose",
        help=(
            "compose writes the container stack's environment (service-name database and upstream); "
            "venv writes a single-server environment (loopback database and upstream, fixed "
            f"checkout path {VENV_SITE_ROOT})"
        ),
    )
    parser.add_argument(
        "--https-port",
        type=int,
        default=443,
        help=(
            "venv mode only: the port Caddy serves HTTPS on (default 443). Use another port "
            "when 443 is taken or the installer cannot bind it"
        ),
    )
    parser.add_argument(
        "--site-root",
        default=VENV_SITE_ROOT,
        help=(
            f"venv mode only: absolute path of the checkout the service runs from (default "
            f"{VENV_SITE_ROOT}). Change it only when the site installs somewhere else"
        ),
    )
    parser.add_argument(
        "--state-root",
        default=VENV_STATE_ROOT,
        help=(
            f"venv mode only: absolute path for videos, evidence frames and backups (default "
            f"{VENV_STATE_ROOT}). It must be writable by the service user and is never inside "
            "the checkout"
        ),
    )
    parser.add_argument(
        "--model-sha256",
        default=None,
        help=(
            "Pin for the checkpoint this site installs; defaults to the repository's recommended "
            "value. Only pass this when the site runs a different approved export"
        ),
    )
    args = parser.parse_args()
    # The token belongs in the environment, not in argv: an argument lands in shell history and
    # in the process list of a shared install host.
    channel_env = {name: os.environ.get(name) for name in ALERT_CHANNEL_ENV}
    try:
        initial_password = setup(
            args.host,
            args.rtsp_prefix,
            args.https_bind_address,
            args.edge_subnet,
            args.data_subnet,
            http_prefixes=args.http_prefix,
            telegram_bot_token=channel_env["TELEGRAM_BOT_TOKEN"],
            telegram_chat_id=channel_env["TELEGRAM_CHAT_ID"],
            allow_no_channel=args.allow_no_alert_channel,
            mode=args.mode,
            model_sha256=args.model_sha256,
            site_root=args.site_root,
            state_root=args.state_root,
            https_port=args.https_port,
        )
    except (FileExistsError, FileNotFoundError, ValueError) as exc:
        print(f"Setup failed: {exc}", file=sys.stderr)
        return 2

    print(f"Created {ENV_FILE} with mode 0600")
    if not any((channel_env[name] or "").strip() for name in ALERT_CHANNEL_ENV):
        print(NO_CHANNEL_WARNING, file=sys.stderr)
    print("Initial administrator username: admin")
    print(f"Initial temporary password (shown once): {initial_password}")
    print("The admin must change this password on first sign-in. Deliver credentials privately.")
    print(
        "Trust the Caddy internal CA on approved client devices; do not expose the database or app port directly."
    )
    print(
        "Review .env camera allowlists and permit only the customer's actual source origins and path roots."
    )
    print("Keep the generated backup key and .env backup in separate, access-controlled storage.")
    if args.mode == "venv":
        print(
            "The audit trail's anchor is its own unit: copy "
            "deploy/systemd/nexora-audit-checkpoint.service and "
            "deploy/systemd/nexora-audit-checkpoint.timer next to the API and Caddy units, "
            "then `systemctl enable --now nexora-audit-checkpoint.timer`. It runs "
            "`python -m app.cli audit-checkpoint` hourly. Without it the trail verifies from its "
            "own beginning but cannot see its own tail: the newest audit rows can be deleted and "
            "the verifier still says the trail is intact. "
            "scripts/install_audit_checkpoint_timer.sh does the copy and rewrites the paths when "
            "the site is not installed at /opt/nexora."
        )
        print(
            "Single-server install: create the database, then the two roles with "
            "`psql -d <db> -v migrate_password=... -v app_password=... -v dbname=<db> "
            "-f scripts/db_roles.sql` (passwords are NEXORA_MIGRATE_PASSWORD and "
            "NEXORA_APP_PASSWORD in .env). Run `python -m alembic upgrade head` as "
            "nexora_migrate, then start the API and Caddy units; the API serves as nexora_app. "
            "The sequence is docs/INSTALL_KIT_AR.md, path A."
        )
    else:
        print(
            "Start the stack with: docker compose up --build -d. A fresh volume creates the two "
            "roles from docker/postgres-init/10-nexora-roles.sh before the app starts."
        )
        print(
            "An existing volume does not run that file: add NEXORA_APP_PASSWORD and "
            "NEXORA_MIGRATE_PASSWORD to .env, run scripts/upgrade_to_two_roles.sql as the "
            "database owner, then start the stack."
        )
        print(
            "The stack anchors the audit trail by itself: the `checkpoint` service runs "
            "`python -m app.cli audit-checkpoint` hourly in the app image, so the container "
            "install needs no host cron. `docker compose logs checkpoint` shows the row it wrote, "
            "and a run that could not anchor says so there instead of going quiet."
        )
        print("The sequence is docs/INSTALL_KIT_AR.md, path B.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
