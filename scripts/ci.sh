#!/usr/bin/env bash
#
# The industrial pipeline, defined once.
#
# Every command the quality gates run lives in this file. .github/workflows/industrial-ci.yml
# calls a stage and restates nothing, so "what I ran locally" and "what CI runs" are the same
# commands, in the same order, with the same path lists and the same flags. A new path, flag or
# check is added here, once, and both places get it.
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
#   deployed   the deployment image against the compose database: it applies its own
#              migrations, and with Model/ppe.pt provisioned the whole stack comes up and the
#              browser suite runs against it through Caddy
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
    npm run test:e2e || exit 1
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

  # A site is installed with the checkpoint provisioned beside the stack. It is deliberately
  # not in this repository and the serving process fails closed without it, so the part that
  # needs the artifact runs where the artifact exists, and says so where it does not.
  if [ ! -f Model/ppe.pt ]; then
    printf '\nNOTICE: Model/ppe.pt is not provisioned here, so the serving process cannot start\n'
    printf 'NOTICE: (it fails closed by design) and the browser suite was NOT run against the\n'
    printf 'NOTICE: deployed stack. The compose database, the migration the image runs itself and\n'
    printf 'NOTICE: the migrated schema were all exercised above.\n'
    return 0
  fi

  log "deployed: bring up the full stack behind Caddy"
  docker compose up -d app proxy || return 1

  log "deployed: wait for /api/v1/ready through Caddy"
  local ready=0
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

  log "deployed: browser tests against the deployed stack"
  (
    cd frontend || exit 1
    npm ci || exit 1
    install_pinned_browser || exit 1
    PLAYWRIGHT_BASE_URL="https://$host" npm run test:e2e || exit 1
  )
}

run_stage() {
  case "$1" in
    backend) stage_backend ;;
    postgres) stage_postgres ;;
    frontend) stage_frontend ;;
    docker) stage_docker ;;
    deployed) stage_deployed ;;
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
