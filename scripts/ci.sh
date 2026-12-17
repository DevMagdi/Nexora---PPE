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
#   backend    ruff check, ruff format --check, compileall, pytest on SQLite with the
#              coverage gate
#   postgres   alembic upgrade head on PostgreSQL, then the same pytest run against it
#   frontend   npm ci, lint, format check, unit tests, build, browser tests against the build
#   docker     docker build of docker/Dockerfile, then the artifact inside the image
#   deployed   the deployment image against the compose database: the installer's own .env,
#              then the migration the serving process runs itself, then the schema check
#   deployed-e2e
#              the serving half: app, Caddy, readiness, and the browser suite through the
#              deployed frontend. NOT run by CI yet - it needs Model/ppe.pt provisioned and a
#              seeded database with the accounts the real-API specs sign in as. See its header.
#
# Environment:
#   PYTHON             interpreter for the backend stages (default: python3). Must be 3.11:
#                      CI uses 3.11, docker/Dockerfile uses 3.11, and pyproject says so.
#   TEST_DATABASE_URL  postgresql+asyncpg:// URL for the postgres stage. Point it at an empty
#                      database: the stage applies the migrations from scratch.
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
  log "postgres: alembic upgrade head"
  DATABASE_URL="$TEST_DATABASE_URL" "$PYTHON" -m alembic upgrade head || return 1

  log "postgres: schema is at head"
  DATABASE_URL="$TEST_DATABASE_URL" "$PYTHON" - <<'PY' || return 1
import asyncio
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings

REQUIRED = {"users", "sites", "cameras", "violations", "alert_log", "alembic_version"}


async def main() -> int:
    engine = create_async_engine(settings.DATABASE_URL)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                text("select table_name from information_schema.tables where table_schema = 'public'")
            )
            present = {row[0] for row in rows}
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
    "$PYTHON" -m pytest -q --junitxml=test-results/backend-postgres.xml || return 1
}

# The browser version is pinned by package-lock.json either way. --with-deps additionally
# installs the browser's system libraries through the host package manager, which needs root:
# CI has it, a developer's shell may not.
install_pinned_browser() {
  if [ "$(id -u)" = "0" ] || command -v sudo >/dev/null 2>&1; then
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

  log "deployed: the image applies its own migrations to the compose database"
  docker run --rm \
    --network "$network" \
    "${deployed_env[@]}" \
    --entrypoint python \
    "$IMAGE" -c '
import asyncio

from app.main import init_db, upgrade_database

asyncio.run(upgrade_database())
asyncio.run(init_db())
' || return 1

  log "deployed: the migrated schema is the one the product expects"
  docker run --rm \
    --network "$network" \
    "${deployed_env[@]}" \
    --entrypoint python \
    "$IMAGE" -c '
import asyncio
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings

REQUIRED = {"users", "sites", "cameras", "violations", "alert_log", "alembic_version"}


async def main() -> int:
    engine = create_async_engine(settings.DATABASE_URL)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "select table_name from information_schema.tables "
                    "where table_schema = :schema"
                ),
                {"schema": "public"},
            )
            present = {row[0] for row in rows}
    finally:
        await engine.dispose()
    missing = REQUIRED - present
    if missing:
        print(f"missing tables after migration: {sorted(missing)}", file=sys.stderr)
        return 1
    print(f"tables present: {len(present)}")
    return 0


sys.exit(asyncio.run(main()))
' || return 1

  # This stage stops here on purpose, and says so where a reviewer will see it. The serving
  # half - app, Caddy, the browser suite - is `scripts/ci.sh deployed-e2e`, which needs the
  # provisioned checkpoint and a seeded database. A green tick on a job that did not run the
  # browser suite would read as "the deployed stack was verified", which it was not.
  printf '\nNOTICE: this stage did not start the app and did not run the browser suite.\n'
  printf 'NOTICE: The serving half is `scripts/ci.sh deployed-e2e`; it needs Model/ppe.pt, which\n'
  printf 'NOTICE: is not in this repository and which the serving process fails closed without.\n'
  printf 'NOTICE: What ran: the installer .env, the image, the compose database, the migration\n'
  printf 'NOTICE: the image runs itself, and the migrated schema.\n'
  if [ -n "${GITHUB_ACTIONS:-}" ]; then
    echo "::warning title=Deployed stack not verified::this job exercised the database and the image's own migration; it did not start the app and did not run the browser suite against it, because Model/ppe.pt is not provisioned. scripts/ci.sh deployed-e2e is the serving half and is not in CI."
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
      {
        printf '### Deployed stack: database and migration only\n\n'
        printf 'The app was not started and the browser suite did not run against it. '
        printf '`Model/ppe.pt` is not provisioned in CI and the serving process fails closed '
        printf 'without it. `scripts/ci.sh deployed-e2e` is the serving half; it is not in CI.\n'
      } >>"$GITHUB_STEP_SUMMARY"
    fi
  fi
}

# The serving half of the deployed stack: the app and Caddy come up against the compose
# database, and the browser suite runs through the deployed frontend.
#
# Not in CI, and not green anywhere yet. Three things are missing before it can run:
#   * Model/ppe.pt, the provisioned checkpoint. The serving process fails closed without it.
#   * An alert channel. The .env the `deployed` stage writes is APP_ENV=prod with no channel, and
#     app.main's lifespan calls assert_delivery_configured(), which raises in prod when nothing
#     can deliver. Export TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (or add them to .env) between
#     the two stages, or /api/v1/ready is never reached even with the checkpoint and a seeded
#     database.
#   * A seeded database with the accounts the real-API specs sign in as (REAL_API=1,
#     REAL_STATE pointing at a Playwright storage state). Without REAL_API those specs skip,
#     and they are the only ones that exercise the backend through the UI - a green run that
#     skips them proves less than it looks.
# Run it by hand on a machine that has all three: `scripts/ci.sh deployed deployed-e2e`.
stage_deployed_e2e() {
  check_interpreter || return 1
  local host=${DEPLOY_HOST:-mantik.ci.lan}

  if [ ! -f Model/ppe.pt ]; then
    err "Model/ppe.pt is not provisioned: the serving process fails closed without it, so the deployed browser run cannot happen"
    return 1
  fi

  log "deployed-e2e: bring up the full stack behind Caddy"
  docker compose up -d app proxy || return 1

  log "deployed-e2e: wait for /api/v1/ready through Caddy"
  local ready=0 attempt
  for attempt in $(seq 1 90); do
    if curl --fail --silent --show-error --insecure \
      --resolve "$host:443:127.0.0.1" "https://$host/api/v1/ready" >/dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 2
  done
  if [ "$ready" != "1" ]; then
    docker compose logs app
    err "the deployed stack never reported ready"
    return 1
  fi

  log "deployed-e2e: browser tests through the deployed frontend"
  (
    cd frontend || exit 1
    npm ci || exit 1
    install_pinned_browser || exit 1
    CI=true \
      PLAYWRIGHT_BASE_URL="https://$host" \
      REAL_API=1 \
      REAL_STATE="${REAL_STATE:-}" \
      npm run test:e2e || exit 1
  )
}

run_stage() {
  case "$1" in
    backend) stage_backend ;;
    postgres) stage_postgres ;;
    frontend) stage_frontend ;;
    docker) stage_docker ;;
    deployed) stage_deployed ;;
    deployed-e2e) stage_deployed_e2e ;;
    *)
      err "unknown stage: $1"
      return 2
      ;;
  esac
}

if [ "$#" -eq 0 ]; then
  set -- backend postgres frontend docker deployed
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
