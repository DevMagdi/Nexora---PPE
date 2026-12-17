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
    # The browser version is pinned by package-lock.json either way. --with-deps additionally
    # installs the browser's system libraries through the host package manager, which needs
    # root: CI has it, a developer's shell may not.
    if [ "$(id -u)" = "0" ] || command -v sudo >/dev/null 2>&1; then
      npx playwright install --with-deps chromium || exit 1
    else
      npx playwright install chromium || exit 1
    fi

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

run_stage() {
  case "$1" in
    backend) stage_backend ;;
    postgres) stage_postgres ;;
    frontend) stage_frontend ;;
    docker) stage_docker ;;
    *)
      err "unknown stage: $1"
      return 2
      ;;
  esac
}

if [ "$#" -eq 0 ]; then
  set -- backend postgres frontend docker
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
