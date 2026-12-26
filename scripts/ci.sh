#!/usr/bin/env bash
#
# The industrial pipeline, defined once.
#
# Every check the quality gates run lives in this file, and no check is restated anywhere else.
# .github/workflows/industrial-ci.yml calls a stage; it still owns the toolchain (python and
# node versions, pip and npm caches), the artifact paths it uploads, the PostgreSQL service and
# its health flags, and TEST_DATABASE_URL for the postgres job. What it does not own is a path
# list, a flag on a check, or a gate: add one here, once, and both places get it.
#
# Usage:
#   scripts/ci.sh                    # every stage, in order
#   scripts/ci.sh backend            # one stage
#   scripts/ci.sh backend frontend   # several
#
# Stages:
#   audit      pip-audit against the hashed locks, npm audit, and gitleaks over the tree.
#              No source change can pass by being untested here: the gate is the known
#              vulnerabilities of the exact versions a deployment installs, and secrets
#              committed by accident.
#   backend    ruff check, ruff format --check, compileall, pytest on SQLite with the
#              coverage gate
#   postgres   alembic upgrade head on PostgreSQL, then the same pytest run against it
#   frontend   npm ci, lint, format check, unit tests, build, browser tests against the build
#   docker     docker build of docker/Dockerfile, then the artifact inside the image
#   deployed   the deployment image against the compose database: the installer's own .env,
#              then the migration the serving process runs itself, then the schema check
#   serving    the serving half, and the only stage that runs the browser suite against a real
#              backend: the application in APP_ENV=prod against PostgreSQL, the built console
#              served by it, a loopback webhook alert channel, a seeded database, and the
#              real-API browser specs. See its header.
#
# Environment:
#   PYTHON             interpreter for the backend stages (default: python3). Must be 3.11:
#                      CI uses 3.11, docker/Dockerfile uses 3.11, and pyproject says so.
#   TEST_DATABASE_URL  postgresql+asyncpg:// URL for the postgres stage. Point it at an empty
#                      database: the stage applies the migrations from scratch.
#   SERVING_DATABASE_URL
#                      postgresql+asyncpg:// URL for the serving stage. Its own empty database:
#                      not the postgres stage's, and not the demo dataset's. The stage empties
#                      it and seeds the CI accounts (ids 1 and 2) itself.
#   CI_IMAGE           image tag for the docker stage (default: mantik-ci:local).

set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

PYTHON=${PYTHON:-python3}
IMAGE=${CI_IMAGE:-mantik-ci:local}

# The one path list for the backend. Widening the pipeline means widening this.
PY_PATHS=(app migrations scripts tests)
# Compiled, not linted: scripts/ ships as source and is checked by ruff above.
PY_COMPILE_PATHS=(app migrations scripts)

log() { printf '\n=== %s\n' "$*"; }
err() { printf 'FAIL: %s\n' "$*" >&2; }

check_interpreter() {
  local version
  version=$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null) || {
    err "$PYTHON is not runnable"
    return 1
  }
  if [ "$version" != "3.11" ]; then
    err "$PYTHON is Python $version, the pipeline runs 3.11 (pyproject requires-python, docker/Dockerfile)"
    return 1
  fi
}

stage_backend() {
  check_interpreter || return 1

  log "backend: install requirements/test.txt"
  "$PYTHON" -m pip install -q -r requirements/test.txt || return 1

  log "backend: ruff check ${PY_PATHS[*]}"
  "$PYTHON" -m ruff check "${PY_PATHS[@]}" || return 1

  log "backend: ruff format --check ${PY_PATHS[*]}"
  "$PYTHON" -m ruff format --check "${PY_PATHS[@]}" || return 1

  log "backend: compileall ${PY_COMPILE_PATHS[*]}"
  "$PYTHON" -m compileall -q "${PY_COMPILE_PATHS[@]}" || return 1

  log "backend: pytest (SQLite, coverage gate)"
  mkdir -p test-results || return 1
  "$PYTHON" -m pytest -q \
    --cov=app \
    --cov-fail-under=75 \
    --cov-report=term-missing \
    --cov-report=xml:test-results/coverage.xml \
    --junitxml=test-results/backend.xml || return 1
}

stage_postgres() {
  check_interpreter || return 1

  if [ -z "${TEST_DATABASE_URL:-}" ]; then
    err "TEST_DATABASE_URL is not set; the postgres stage needs a postgresql+asyncpg:// URL to an empty database"
    return 1
  fi

  log "postgres: install requirements/test-postgres.txt"
  "$PYTHON" -m pip install -q -r requirements/test-postgres.txt || return 1

  # From scratch, every run: an empty schema is what CI's service container hands the job, so
  # the migration check means the same thing on a developer's database as it does there.
  log "postgres: empty the schema"
  DATABASE_URL="$TEST_DATABASE_URL" "$PYTHON" - <<'PY' || return 1
import asyncio
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings


async def main() -> int:
    engine = create_async_engine(settings.DATABASE_URL)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("drop schema if exists public cascade"))
            await conn.execute(text("create schema public"))
    finally:
        await engine.dispose()
    return 0


sys.exit(asyncio.run(main()))
PY

  # The migrations, not create_all: batch_alter_table copies a table on SQLite and issues a
  # plain ALTER on PostgreSQL, so this is the only place a migration that locks a live table
  # can be seen before a client install.
  # Both URLs, because alembic resolves the migration role first: an ambient
  # MIGRATION_DATABASE_URL in a developer's shell would migrate that database and leave this
  # one empty, which is the same defect the deployed stage had in a different shape.
  log "postgres: alembic upgrade head"
  DATABASE_URL="$TEST_DATABASE_URL" MIGRATION_DATABASE_URL="$TEST_DATABASE_URL" \
    "$PYTHON" -m alembic upgrade head || return 1

  log "postgres: schema is at head"
  DATABASE_URL="$TEST_DATABASE_URL" MIGRATION_DATABASE_URL="$TEST_DATABASE_URL" \
    "$PYTHON" - <<'PY' || return 1
import asyncio
import sys

from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings

REQUIRED = {"users", "sites", "cameras", "violations", "alert_log", "alembic_version"}


async def _tables(conn) -> set[str]:
    """The tables this database has, whatever dialect it speaks.

    This asked information_schema, which is PostgreSQL only: the stage that runs the same app
    on SQLite died with "no such table: information_schema.tables" before it could check
    anything. The inspector answers the same question through the dialect, so a genuinely
    missing table is still reported as missing rather than swallowed.
    """
    return set(await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))


async def main() -> int:
    engine = create_async_engine(settings.DATABASE_URL)
    try:
        async with engine.connect() as conn:
            present = await _tables(conn)
    finally:
        await engine.dispose()
    missing = REQUIRED - present
    if missing:
        print(f"missing tables after migration: {sorted(missing)}", file=sys.stderr)
        return 1
    print(f"tables present: {len(present)}")
    return 0


sys.exit(asyncio.run(main()))
PY

  log "postgres: pytest"
  mkdir -p test-results || return 1
  TEST_DATABASE_URL="$TEST_DATABASE_URL" DATABASE_URL="$TEST_DATABASE_URL" \
    MIGRATION_DATABASE_URL="$TEST_DATABASE_URL" \
    "$PYTHON" -m pytest -q --junitxml=test-results/backend-postgres.xml || return 1
}

# The browser version is pinned by package-lock.json either way. --with-deps additionally
# installs the browser's system libraries through the host package manager, which needs root:
# CI has it, a developer's shell may not.
install_pinned_browser() {
  # sudo being on PATH is not the same as sudo working: a container can ship the binary with
  # no-new-privileges set, and then --with-deps fails the stage instead of falling back.
  if [ "$(id -u)" = "0" ] || sudo -n true 2>/dev/null; then
    npx playwright install --with-deps chromium
  else
    npx playwright install chromium
  fi
}

stage_frontend() {
  (
    cd frontend || exit 1

    log "frontend: npm ci"
    npm ci || exit 1

    log "frontend: lint"
    npm run lint || exit 1

    log "frontend: format:check"
    npm run format:check || exit 1

    log "frontend: unit tests"
    npm test || exit 1

    # `npm test` used to be `vitest run src`, so a unit test dropped under
    # frontend/tests/ was silently skipped. The path list now lives in vite.config.ts and this
    # reads back what it actually collects: tests/unit included, the Playwright specs not.
    log "frontend: vitest collects every unit-test path"
    collected=$(npx vitest list --filesOnly) || exit 1
    if ! printf '%s\n' "$collected" | grep -q '^tests/unit/'; then
      echo "vitest does not collect tests/unit/**; the unit-test path list is too narrow" >&2
      exit 1
    fi
    if printf '%s\n' "$collected" | grep -q '^tests/e2e/'; then
      echo "vitest is collecting the Playwright specs; exclude tests/e2e" >&2
      exit 1
    fi

    log "frontend: build"
    npm run build || exit 1

    log "frontend: the build produced a bundle"
    test -f dist/index.html || { echo "dist/index.html is missing" >&2; exit 1; }
    grep -q 'src="/assets/' dist/index.html || {
      echo "dist/index.html does not reference a hashed asset; the build is not the artifact" >&2
      exit 1
    }

    log "frontend: install the pinned browser"
    install_pinned_browser || exit 1

    log "frontend: browser tests against the built bundle"
    # CI=true here as well as in CI: the workflow used to pass it to this step, and leaving it
    # off locally made the reporter - and so the run - a different run.
    CI=true npm run test:e2e || exit 1
  )
}

stage_docker() {
  command -v docker >/dev/null 2>&1 || {
    err "docker is required for the docker stage and is not on PATH"
    return 1
  }

  log "docker: build docker/Dockerfile"
  docker build --file docker/Dockerfile --tag "$IMAGE" . || return 1

  log "docker: the image carries the built console"
  # The image is never executed by the pipeline: it is started by docker-compose at a site.
  # What is checked here is that the Dockerfile really produced the artifact the console is
  # served from, and that the Python the image ships can import its own dependencies.
  docker run --rm --entrypoint sh "$IMAGE" -c '
    set -e
    test -f /app/frontend/dist/index.html
    grep -q "src=\"/assets/" /app/frontend/dist/index.html
    if grep -q "/src/main.tsx" /app/frontend/dist/index.html; then
      echo "the image serves the dev entry, not a build" >&2
      exit 1
    fi
    test -f /app/app/main.py
    python -c "import fastapi, uvicorn, asyncpg, sqlalchemy"
    # An image whose application package does not import is not a deployment. This does not
    # start the process (it needs a database and the checkpoint); it proves the package and its
    # configuration load inside the image.
    python -c "import app.main"
  ' || return 1
}

stage_deployed() {
  check_interpreter || return 1
  local tool
  for tool in docker curl; do
    command -v "$tool" >/dev/null 2>&1 || {
      err "$tool is required for the deployed stage"
      return 1
    }
  done
  docker compose version >/dev/null 2>&1 || {
    err "docker compose v2 is required for the deployed stage"
    return 1
  }

  local host=${DEPLOY_HOST:-mantik.ci.lan}

  log "deployed: install requirements/test.txt"
  "$PYTHON" -m pip install -q -r requirements/test.txt || return 1

  # The installer refuses a site with no camera network and no alert channel: a plant that
  # cannot watch anything or tell anyone is not an installation. The CI installation names a
  # documentation-range camera network and no channel, which is what it is.
  log "deployed: generate the installation .env (scripts/setup_onprem.py)"
  "$PYTHON" scripts/setup_onprem.py \
    --host "$host" \
    --rtsp-prefix "${DEPLOY_RTSP_PREFIX:-rtsp://192.168.10.}" \
    --allow-no-alert-channel || return 1

  log "deployed: build the deployment image"
  docker build --file docker/Dockerfile --tag "$IMAGE" . || return 1

  log "deployed: bring up the database from docker-compose.yml"
  docker compose up -d db || return 1
  local db_container attempt
  db_container=$(docker compose ps -q db)
  for attempt in $(seq 1 60); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$db_container")" = "healthy" ] && break
    sleep 2
  done
  if [ "$(docker inspect -f '{{.State.Health.Status}}' "$db_container")" != "healthy" ]; then
    docker compose logs db
    err "the compose database never became healthy"
    return 1
  fi

  # The serving process migrates itself, so this is the migration a site actually runs: the
  # deployment image, the deployment database, the deployment's credentials. The image's own
  # app service cannot run this step because docker-compose.yml binds the provisioned
  # checkpoint into it and CI has no checkpoint (see the notice below).
  # The environment the stack actually gives the app, as Compose resolves it: env_file values
  # merged in, interpolation done, quotes stripped. `docker run --env-file .env` is not the
  # same thing - it passes the file's quoting through, and Settings then reads "'HS256'" and
  # "'false'" and refuses to start.
  local network
  network=$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}}{{"\n"}}{{end}}' "$db_container" | head -1)
  local deployed_env=()
  while IFS= read -r assignment; do
    [ -n "$assignment" ] && deployed_env+=(-e "$assignment")
  done < <("$PYTHON" - <<'PY'
import subprocess

import yaml

config = yaml.safe_load(
    subprocess.run(["docker", "compose", "config"], check=True, capture_output=True, text=True).stdout
)
for key, value in sorted(config["services"]["app"]["environment"].items()):
    print(f"{key}={value}")
PY
) || return 1
  if [ "${#deployed_env[@]}" -eq 0 ]; then
    err "docker compose config produced no environment for the app service"
    return 1
  fi

  # Migration and check are one container on purpose. Two separate `docker run` calls share only a
  # network, so a database that lives in the container's own filesystem (the template's
  # `sqlite+aiosqlite:///./ppe_detection.db`) is written by the first and gone for the second:
  # the check reported every table missing while the migration had in fact succeeded. The check
  # also reads through `migration_database_url()` - the URL alembic itself resolves - and prints
  # the database it read, so a serving role and a migration role that disagree are visible
  # rather than reported as a missing schema.
  log "deployed: the image migrates the compose database, then reads the schema it wrote"
  docker run --rm \
    --network "$network" \
    "${deployed_env[@]}" \
    --entrypoint python \
    "$IMAGE" -c '
import asyncio
import sys
from pathlib import Path

from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.db.session import migration_database_url
from app.main import init_db, upgrade_database

REQUIRED = {"users", "sites", "cameras", "violations", "alert_log", "alembic_version"}


def _target(url: str) -> str:
    """The database behind a URL: dialect and name, never credentials.

    A relative SQLite path is printed absolute, which is what makes a throwaway in-container
    file obvious instead of looking like the database next to the app.
    """
    parsed = make_url(url)
    backend = parsed.get_backend_name()
    database = parsed.database or ""
    if backend == "sqlite" and database and database != ":memory:":
        database = str(Path(database).resolve())
    return f"{backend} database {database}"


async def _tables(url: str) -> set[str]:
    """The tables this database has, whatever dialect it speaks - see the postgres stage."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return set(
                await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names())
            )
    finally:
        await engine.dispose()


async def main() -> int:
    await upgrade_database()
    await init_db()

    migration_url = migration_database_url()
    wrote = await _tables(migration_url)
    print(f"schema: the migration wrote {_target(migration_url)}, {len(wrote)} tables")
    missing = REQUIRED - wrote
    if missing:
        print(f"missing tables after migration: {sorted(missing)}", file=sys.stderr)
        return 1

    serving_url = settings.DATABASE_URL
    if serving_url != migration_url:
        serves = await _tables(serving_url)
        print(f"schema: the serving role reads {_target(serving_url)}, {len(serves)} tables")
        missing = REQUIRED - serves
        if missing:
            print(
                f"tables the serving role cannot see: {sorted(missing)}",
                file=sys.stderr,
            )
            return 1
    return 0


sys.exit(asyncio.run(main()))
' || return 1

  # This stage stops here on purpose, and says so where a reviewer will see it. It proves the
  # installer's .env, the image, the compose database and the migration the image runs itself.
  # The serving half - the app process, the console it serves and the browser suite - is
  # `scripts/ci.sh serving`, and CI runs it as its own job.
  printf '\nNOTICE: this stage did not start the app and did not run the browser suite.\n'
  printf 'NOTICE: It exercised the installer .env, the image, the compose database and the\n'
  printf 'NOTICE: migration the image runs itself. The serving half is `scripts/ci.sh serving`,\n'
  printf 'NOTICE: which CI runs as the `serving` job.\n'
  if [ -n "${GITHUB_ACTIONS:-}" ]; then
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
      {
        printf '### Deployed stack: database and migration only\n\n'
        printf 'This job exercised the installer .env, the image, the compose database and the '
        printf 'migration the image runs itself. The app process and the browser suite are the '
        printf '`serving` job (`scripts/ci.sh serving`).\n'
      } >>"$GITHUB_STEP_SUMMARY"
    fi
  fi
}

# The serving half of the deployed stack, and the only stage that runs the browser suite
# against a real backend.
#
# The `deployed` stage proves the installer's .env, the image, the compose database and the
# migration the image runs itself, then stops. This stage is where the app starts: the same
# application package and the same `uvicorn app.main:app` entrypoint the container runs, in
# APP_ENV=prod, against a real PostgreSQL, serving the built console, with the real-API browser
# specs signing in and editing real rows.
#
# The three things the retired `deployed-e2e` stage listed as missing, and what answers each:
#   * the checkpoint. The approved Model/ppe.pt is a deployment artifact: it is not in this
#     repository and CI must not download it. The stage builds tests/serving/build_stub_onnx.py
#     into .serving/ppe_ci_stub.onnx and binds PPE_MODEL_PATH to that. The stub is generated
#     (git-ignored), lives outside Model/, reads no pixels and carries no accuracy, and is
#     never given a PPE_MODEL_SHA256 pin - that pin guards the real artifact. The stage says in
#     its own output that the app ran without approved weights and that inference quality is
#     not exercised here.
#   * the alert channel. A production install refuses to start when no alert can reach anybody.
#     The stage runs tests/serving/webhook_sink.py on the loopback interface, points
#     WEBHOOK_URL at it, and tests/serving/check_alert_channel.py posts a real alert through the
#     application's own WebhookHandler and requires the sink to record it. No third-party token,
#     and APP_ENV stays prod: switching it to dev would switch off the production secret and
#     channel checks this stage exists to exercise.
#   * the database. SERVING_DATABASE_URL is its own database, emptied at the start of the run;
#     the app applies its own migrations, then tests/serving/seed.py writes the accounts the
#     real-API specs address (ids 1 and 2, reserved for CI). It is a CI fixture, not the demo
#     dataset, and it shares no database with it.
#
# The browser run is deterministic: the two real-API specs only, one project, one worker. The
# mocked suite is the `frontend` stage's job - running it again here would prove nothing about
# the backend, and two copies of the real specs in two projects would race on the same rows.
#
# What this stage does not do, written down so it is not mistaken for covered:
#   * No CI step runs the built image as a server. The `docker` stage builds it and checks its
#     contents, the `deployed` stage runs its migration step, and the process verified here is
#     the source tree's, not the image's. That gap is older than this stage.
#   * It does not reuse the compose healthcheck's literal command. That probe is
#     http://127.0.0.1:8000/api/v1/ready (docker-compose.yml:57-70), and in APP_ENV=prod the app
#     answers 400 "HTTPS is required" to any request whose scheme is not https and whose
#     X-Forwarded-Proto is not https (app/main.py:215-224). On a real installation that
#     healthcheck therefore reports the app container unhealthy while it is serving. This stage
#     probes the same endpoint over TLS. The installation's fix is a forwarded-proto header on
#     that probe, or probing through Caddy - not a switch to /health, which would drop the
#     database and camera checks. It is a separate defect and is deliberately not changed here.
stage_serving() {
  check_interpreter || return 1

  local tool
  for tool in npm node curl openssl; do
    command -v "$tool" >/dev/null 2>&1 || {
      err "$tool is required for the serving stage"
      return 1
    }
  done
  if [ -z "${SERVING_DATABASE_URL:-}" ]; then
    err "SERVING_DATABASE_URL is not set; the serving stage needs its own empty database, not the postgres stage's and not the demo dataset's"
    return 1
  fi

  local port=${SERVING_PORT:-8443}
  local sink_port=${SERVING_WEBHOOK_PORT:-9099}
  local run_dir=.serving

  (
    rm -rf "$run_dir" || exit 1
    mkdir -p "$run_dir/frames" "$run_dir/backups" "$run_dir/videos/uploads" "$run_dir/tls" ||
      exit 1

    log "serving: install requirements/serving.txt"
    "$PYTHON" -m pip install -q -r requirements/serving.txt || exit 1

    # From scratch, every run: the seed asserts the ids the specs address, and those ids only
    # exist on a database that has never held another installation's rows.
    log "serving: empty the serving database"
    if ! DATABASE_URL="$SERVING_DATABASE_URL" "$PYTHON" - <<'PY'
import asyncio
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings


async def main() -> int:
    engine = create_async_engine(settings.DATABASE_URL)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("drop schema if exists public cascade"))
            await conn.execute(text("create schema public"))
    finally:
        await engine.dispose()
    return 0


sys.exit(asyncio.run(main()))
PY
    then
      err "the serving database could not be emptied"
      exit 1
    fi

    umask 077
    log "serving: provision the two database roles"
    if ! command -v psql >/dev/null 2>&1; then
      err "psql is required: the serving stage runs docker/postgres-init/10-nexora-roles.sh"
      exit 1
    fi
    if ! SERVING_DATABASE_URL="$SERVING_DATABASE_URL" "$PYTHON" >"$run_dir/db_vars" <<'PY'
import os
import secrets
import string
from urllib.parse import unquote, urlsplit

raw = os.environ["SERVING_DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1)
parts = urlsplit(raw)
database = parts.path.lstrip("/")
host = parts.hostname or "127.0.0.1"
port = parts.port or 5432


def _password() -> str:
    return "Qz7" + "".join(
        secrets.choice(string.ascii_letters + string.digits) for _ in range(29)
    )


app_password = _password()
migrate_password = _password()
values = {
    "PGHOST": host,
    "PGPORT": str(port),
    "PGUSER": unquote(parts.username or ""),
    "PGDATABASE": database,
    "POSTGRES_USER": unquote(parts.username or ""),
    "POSTGRES_DB": database,
    "NEXORA_APP_PASSWORD": app_password,
    "NEXORA_MIGRATE_PASSWORD": migrate_password,
    "APP_URL": f"postgresql+asyncpg://nexora_app:{app_password}@{host}:{port}/{database}",
    "MIGRATE_URL": f"postgresql+asyncpg://nexora_migrate:{migrate_password}@{host}:{port}/{database}",
}
if parts.password:
    values["PGPASSWORD"] = unquote(parts.password)
for key, value in values.items():
    print(f"{key}='{value}'")
PY
    then
      err "the serving database roles could not be provisioned"
      exit 1
    fi
    # Exported, because the init script reads its connection and its passwords from the
    # environment the way the postgres image hands them to it.
    set -a
    # shellcheck disable=SC1091
    . "$run_dir/db_vars"
    set +a
    # The file a compose install runs on a fresh volume, not a second copy of it: CI and the
    # customer execute the same SQL, including the REVOKE this stage used to skip.
    if ! sh docker/postgres-init/10-nexora-roles.sh; then
      err "the serving database roles could not be provisioned"
      exit 1
    fi
    # The init script skips a role that already exists, so a reused CI cluster keeps its old
    # password and the URLs below would not connect: set both here, on every run.
    if ! psql -v ON_ERROR_STOP=1 \
        -c "ALTER ROLE nexora_app WITH LOGIN PASSWORD '$NEXORA_APP_PASSWORD'" \
        -c "ALTER ROLE nexora_migrate WITH LOGIN PASSWORD '$NEXORA_MIGRATE_PASSWORD'" \
        >/dev/null; then
      err "the serving database role passwords could not be set"
      exit 1
    fi
    serving_app_url="$APP_URL"
    serving_migrate_url="$MIGRATE_URL"

    log "serving: build the CI checkpoint stub (no approved weights are used)"
    "$PYTHON" tests/serving/build_stub_onnx.py --output "$run_dir/ppe_ci_stub.onnx" || exit 1

    log "serving: write the installation environment (APP_ENV=prod)"
    if ! SERVING_PORT="$port" SERVING_WEBHOOK_PORT="$sink_port" \
      SERVING_APP_URL="$serving_app_url" SERVING_MIGRATE_URL="$serving_migrate_url" \
      "$PYTHON" - >"$run_dir/env" <<'PY'
import os
import secrets
import string
from pathlib import Path

root = Path.cwd()
port = os.environ["SERVING_PORT"]
sink_port = os.environ["SERVING_WEBHOOK_PORT"]

# Three character classes by construction, no shell metacharacters, no placeholder token, and
# never the username: the production config refuses anything else.
password = "Qz7" + "".join(
    secrets.choice(string.ascii_letters + string.digits) for _ in range(30)
)

values = {
    # The deployment's own environment shape, in the deployment's own mode.
    "APP_ENV": "prod",
    "LOG_LEVEL": "INFO",
    "DB_SQL_ECHO": "false",
    # The app serves as the non-owner role; migrations run as the role that owns the schema,
    # so the audit table is append-only for the process that serves requests.
    "DATABASE_URL": os.environ["SERVING_APP_URL"],
    "MIGRATION_DATABASE_URL": os.environ["SERVING_MIGRATE_URL"],
    # The browser talks to this process directly over TLS, so the only trusted origin is its
    # own. Production refuses a wildcard, an http origin, and any request that arrives without
    # HTTPS, which is why the stage terminates TLS in the app rather than in front of it.
    "CORS_ORIGINS": f"https://127.0.0.1:{port}",
    "ALLOWED_HOSTS": "127.0.0.1",
    "JWT_SECRET": secrets.token_urlsafe(48),
    "AUDIT_CHAIN_KEY": secrets.token_urlsafe(32),
    "BOOTSTRAP_USERNAME": "site.admin",
    "BOOTSTRAP_PASSWORD": password,
    "BACKUP_ENCRYPTION_KEY": secrets.token_urlsafe(32),
    "CAMERA_CREDENTIAL_KEY": secrets.token_urlsafe(32),
    # The installer's documentation-range camera network; no camera is created by this stage.
    "ALLOWED_RTSP_PREFIXES": "rtsp://192.168.10.",
    "ENABLE_USB_SOURCES": "false",
    "ALLOW_LOOPBACK_HTTP_SOURCES": "false",
    "ALLOW_LOOPBACK_RTSP_SOURCES": "false",
    "ALLOWED_VIDEO_DIR": str(root / ".serving" / "videos"),
    "UPLOADS_DIR": str(root / ".serving" / "videos" / "uploads"),
    "FRAMES_DIR": str(root / ".serving" / "frames"),
    "BACKUP_DIR": str(root / ".serving" / "backups"),
    # The generated stub, not the approved weight, and deliberately unpinned.
    "PPE_MODEL_PATH": str(root / ".serving" / "ppe_ci_stub.onnx"),
    "PPE_MODEL_BACKEND": "onnx",
    # The loopback sink: a real channel with no third-party credential.
    "WEBHOOK_URL": f"http://127.0.0.1:{sink_port}/alerts",
    "DETECTION_CONFIDENCE": "0.50",
}
for key, value in values.items():
    if "'" in value:
        raise SystemExit(f"{key} cannot be written to a sourced environment file")
    print(f"{key}='{value}'")
PY
    then
      err "the installation environment could not be written"
      exit 1
    fi
    test -s "$run_dir/env" || {
      err "the installation environment is empty"
      exit 1
    }

    # shellcheck disable=SC1091
    set -a
    . "$run_dir/env" || exit 1
    set +a

    log "serving: build the console the application serves"
    (
      cd frontend || exit 1
      # A clean `npm ci` is the right install on a CI runner. In a sandbox whose calls are
      # capped at two minutes it cannot finish, and it would delete a node_modules that is
      # already installed from this lock file. Use the tree that is there, after checking it
      # matches the lock, and record that this is an environment adaptation.
      if [ "${SERVING_SKIP_CLEAN_INSTALL:-0}" = "1" ]; then
        log "serving: reusing the installed node_modules (SERVING_SKIP_CLEAN_INSTALL=1)"
        npm ls --depth=0 >/dev/null 2>&1 || {
          err "node_modules does not satisfy package.json; run npm ci where there is time"
          exit 1
        }
      else
        npm ci || exit 1
      fi
      npm run build || exit 1
    ) || exit 1
    test -f frontend/dist/index.html || {
      err "frontend/dist/index.html is missing; the app would serve an API with no console"
      exit 1
    }
    grep -q 'src="/assets/' frontend/dist/index.html || {
      err "the console build does not reference a hashed asset; that is not the artifact"
      exit 1
    }

    log "serving: a certificate for the loopback address"
    openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=127.0.0.1" \
      -addext "subjectAltName=IP:127.0.0.1" \
      -keyout "$run_dir/tls/key.pem" -out "$run_dir/tls/cert.pem" \
      >"$run_dir/openssl.log" 2>&1 || {
      cat "$run_dir/openssl.log"
      err "could not generate the loopback certificate"
      exit 1
    }

    log "serving: start the loopback alert sink"
    "$PYTHON" tests/serving/webhook_sink.py --port "$sink_port" --log "$run_dir/webhook.log" \
      >"$run_dir/webhook-sink.log" 2>&1 &
    local sink_pid=$!

    log "serving: start the application (APP_ENV=prod, the container's own entrypoint)"
    "$PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$port" \
      --ssl-keyfile "$run_dir/tls/key.pem" --ssl-certfile "$run_dir/tls/cert.pem" \
      >"$run_dir/app.log" 2>&1 &
    local app_pid=$!

    cleanup() {
      kill "$app_pid" "$sink_pid" 2>/dev/null
      wait "$app_pid" "$sink_pid" 2>/dev/null
    }
    trap cleanup EXIT

    # Fail closed: a stack that does not answer readiness is a red stage, with its own log.
    log "serving: wait for /api/v1/ready"
    local ready=0 attempt body=
    for attempt in $(seq 1 90); do
      if body=$(curl --fail --silent --show-error --insecure \
        "https://127.0.0.1:$port/api/v1/ready" 2>/dev/null); then
        ready=1
        break
      fi
      kill -0 "$app_pid" 2>/dev/null || break
      sleep 2
    done
    if [ "$ready" != "1" ]; then
      printf '\n--- %s ---\n' "$run_dir/app.log"
      tail -n 120 "$run_dir/app.log"
      err "the serving stack never reported ready"
      exit 1
    fi
    printf 'ready: %s\n' "$body"
    case "$body" in
      *'"database":"ok"'*) ;;
      *)
        err "readiness answered without a working database: $body"
        exit 1
        ;;
    esac

    log "serving: the application serves the built console"
    curl --fail --silent --show-error --insecure "https://127.0.0.1:$port/" \
      >"$run_dir/index.html" || exit 1
    grep -q 'src="/assets/' "$run_dir/index.html" || {
      err "the running application did not serve the built console"
      exit 1
    }

    log "serving: seed the accounts the real-API specs address"
    PYTHONPATH="$PWD" "$PYTHON" tests/serving/seed.py || exit 1

    log "serving: an alert reaches the loopback sink"
    WEBHOOK_SINK_LOG="$PWD/$run_dir/webhook.log" PYTHONPATH="$PWD" \
      "$PYTHON" tests/serving/check_alert_channel.py || exit 1

    log "serving: one real sign-in, kept as the browser session"
    PLAYWRIGHT_BASE_URL="https://127.0.0.1:$port" \
      REAL_USERNAME="$BOOTSTRAP_USERNAME" \
      REAL_PASSWORD="$BOOTSTRAP_PASSWORD" \
      REAL_STATE="$PWD/$run_dir/state.json" \
      node frontend/tests/e2e/real-login.mjs || exit 1

    log "serving: install the pinned browser"
    (cd frontend && install_pinned_browser) || exit 1

    log "serving: the real-API browser specs against the served stack"
    (
      cd frontend || exit 1
      CI=true \
        PLAYWRIGHT_BASE_URL="https://127.0.0.1:$port" \
        REAL_API=1 \
        REAL_STATE="$PWD/../$run_dir/state.json" \
        npx playwright test tests/e2e/users-real.spec.ts tests/e2e/users-catalogue.spec.ts \
          --project=desktop --workers=1 || exit 1
    ) || exit 1

    log "serving: the real-API specs ran and passed, with no skips"
    "$PYTHON" tests/serving/assert_real_specs.py frontend/test-results/browser-results.json ||
      exit 1

    printf '\nNOTICE: the application ran without the approved weights.\n'
    printf 'NOTICE: Model/ppe.pt is a deployment artifact that is not in this repository, so this\n'
    printf 'NOTICE: stage generated a stub checkpoint (tests/serving/build_stub_onnx.py) and\n'
    printf 'NOTICE: pointed PPE_MODEL_PATH at it. The stub reads no pixels and carries no\n'
    printf 'NOTICE: accuracy: inference quality is not exercised here and this job is no\n'
    printf 'NOTICE: evidence about it.\n'
    printf 'NOTICE: What ran: the app in APP_ENV=prod against PostgreSQL, its own migrations, the\n'
    printf 'NOTICE: built console served by it, a webhook alert delivered to a loopback sink, and\n'
    printf 'NOTICE: the real-API browser specs against that server.\n'
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
      {
        printf '### Serving stack: app, database and console verified\n\n'
        printf 'The application started in `APP_ENV=prod` against PostgreSQL, applied its own '
        printf 'migrations, served the built console, delivered an alert to a loopback webhook '
        printf 'sink, and passed the real-API browser specs.\n\n'
        printf 'It ran **without the approved weights**: `Model/ppe.pt` is not in the repository, '
        printf 'so a generated stub checkpoint was used. The stub reads no pixels and carries no '
        printf 'accuracy; no inference quality was exercised.\n'
      } >>"$GITHUB_STEP_SUMMARY"
    fi
  )
}

stage_audit() {
  check_interpreter || return 1

  log "audit: pip-audit (installed tooling)"
  "$PYTHON" -m pip install -q pip-audit || return 1

  # The locks, not the .txt files: these are the exact versions a deployment installs, so
  # this is the only place a vulnerable transitive pin can be seen before it ships.
  #
  # Accepted advisories live here, one line each, with the reason it cannot be fixed today and
  # the condition that removes it. Everything else stays fatal: an audit that goes quiet
  # whenever it is inconvenient is not a gate, it is decoration.
  #
  # CVE-2026-137940 / GHSA-rr9w-vmjp-9cg9 - Pillow integer overflow in the ImageMath DIV_I and
  # MOD_I operators. The fix is in Pillow 13.1.0, which is not published (PyPI's newest is
  # 13.0.0), so there is no version to move the lock to. The product never calls ImageMath -
  # it decodes JPEG and PNG through Image.open and cv2.imdecode - and the advisory needs a
  # crafted TIFF reaching a divide by -1. Delete this line the day 13.1.0 exists and the locks
  # move to it.
  local -a audit_ignores=(--ignore-vuln CVE-2026-137940)
  local lock
  for lock in requirements/runtime.lock.txt requirements/prod.lock.txt requirements/base.lock.txt; do
    log "audit: pip-audit -r $lock"
    "$PYTHON" -m pip_audit -r "$lock" --strict "${audit_ignores[@]}" || return 1
  done

  log "audit: npm audit (frontend, high and above)"
  ( cd frontend && npm audit --audit-level=high ) || return 1

  # A secret in the tree is a secret in every clone, so the check is on the history as well.
  log "audit: gitleaks"
  if ! command -v gitleaks >/dev/null 2>&1; then
    err "gitleaks is not installed (CI installs it; locally: https://github.com/gitleaks/gitleaks)"
    return 1
  fi
  gitleaks detect --no-banner --redact --exit-code 1 || return 1
}

run_stage() {
  case "$1" in
    audit) stage_audit ;;
    backend) stage_backend ;;
    postgres) stage_postgres ;;
    frontend) stage_frontend ;;
    docker) stage_docker ;;
    deployed) stage_deployed ;;
    serving) stage_serving ;;
    *)
      err "unknown stage: $1"
      return 2
      ;;
  esac
}

if [ "$#" -eq 0 ]; then
  set -- audit backend postgres frontend docker deployed serving
fi

status=0
summary=()
for stage in "$@"; do
  printf '\n######## stage: %s ########\n' "$stage"
  started=$(date +%s)
  if run_stage "$stage"; then
    code=0
  else
    code=$?
    status=1
  fi
  summary+=("stage=$stage exit=$code seconds=$(( $(date +%s) - started ))")
done

printf '\n######## summary ########\n'
printf '%s\n' "${summary[@]}"
exit "$status"
