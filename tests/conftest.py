from __future__ import annotations

import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

# The suite's database is a FILE, not `:memory:`, and the application's own engine is pointed at
# it before the app is imported. Two reasons, both learned the hard way:
#
# `:memory:` gives every connection its own private database, so any code path that opens its own
# connection instead of the fixture's - a background camera task that outlives its test, a module
# that imported the session factory before a monkeypatch landed - reads an empty database and
# fails with "no such table: violations". That failure only appears in a job whose ambient
# environment differs from a developer's, and it cost a red run to find.
#
# And a suite that inherits `DATABASE_URL` from the environment is a suite whose result depends
# on where it runs. The tests name their database here, once; anything that escapes the fixtures
# writes to the same one instead of to `./ppe_detection.db`.
_default_database = Path(tempfile.mkdtemp(prefix="nexora-suite-")) / "suite.db"
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", f"sqlite+aiosqlite:///{_default_database.as_posix()}"
)
os.environ.setdefault("DATABASE_URL", TEST_DATABASE_URL)
os.environ.setdefault("MIGRATION_DATABASE_URL", TEST_DATABASE_URL)
# The same rule for secrets. Settings reads the environment as well as the values a test passes,
# so a shell with JWT_SECRET or AUDIT_CHAIN_KEY exported made the production-configuration tests
# fail on a setting the test never meant to set - and under `env -i` they passed. A suite whose
# result depends on the shell it runs from is not evidence; the tests that need these pass them
# explicitly.
for _ambient_secret in (
    "JWT_SECRET",
    "AUDIT_CHAIN_KEY",
    "BOOTSTRAP_PASSWORD",
    "BACKUP_ENCRYPTION_KEY",
    "CAMERA_CREDENTIAL_KEY",
):
    os.environ.pop(_ambient_secret, None)

# Imported first on purpose: importing the app package installs SQLAlchemy's
# pure-Python fallback when an Application Control policy blocks the compiled
# modules (see app/native_compat.py), so the `sqlalchemy` imports below — here and
# in every test module — keep working on those machines.
from app.native_compat import ensure_sqlalchemy_importable  # isort: skip  # noqa: E402

ensure_sqlalchemy_importable()

from unittest.mock import AsyncMock, MagicMock  # noqa: E402

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.core.auth import create_access_token, hash_password, media_cookie_name  # noqa: E402
from app.db.models import Base, User  # noqa: E402
from app.db.session import get_db  # noqa: E402
from tests.support import open_session  # noqa: E402

# The suite's database. SQLite by default, PostgreSQL when TEST_DATABASE_URL says so: the
# deployment ships PostgreSQL, where a migration is a plain ALTER instead of the table copy
# batch_alter_table performs on SQLite, and where the outer joins in the failure report are
# planned differently. scripts/ci.sh postgres runs this same suite against PostgreSQL.
# The double-submit pair every test client carries: the cookie the page would read and the
# header it would send back. A test that wants to prove the check refuses something removes
# one of the two.
CSRF_TOKEN = "test-csrf-token-2026"
CSRF_HEADERS = {"X-CSRF-Token": CSRF_TOKEN}

# There is deliberately no anyio_backend fixture here. Some async tests used to be marked
# @pytest.mark.anyio, which ran the test on anyio's own event loop while the async fixtures
# stayed on pytest-asyncio's: two loops sharing one asyncpg connection. SQLite's driver
# tolerated that; PostgreSQL answers "another operation is in progress". Every async test now
# runs on the one loop pytest-asyncio owns (asyncio_mode = auto in pyproject.toml).


@pytest.fixture(autouse=True)
async def _reset_webhook_client():
    """The webhook client is process-wide by design; do not leak it between tests."""
    yield
    from app.alerts.webhook_handler import aclose_shared_client

    await aclose_shared_client()


@pytest.fixture(autouse=True)
def _reset_heavy_limits():
    """The heavy-read windows are process-wide by design; do not leak them between tests."""
    from app.core.rate_limit import reset_heavy_limits

    reset_heavy_limits()
    yield
    reset_heavy_limits()


@pytest.fixture(autouse=True)
def camera_credential_key(monkeypatch):
    """A real deployment always has this key; tests that check a missing key clear it."""
    import base64
    import secrets as _secrets

    from app.core.config import settings

    if not settings.CAMERA_CREDENTIAL_KEY:
        monkeypatch.setattr(
            settings,
            "CAMERA_CREDENTIAL_KEY",
            base64.urlsafe_b64encode(_secrets.token_bytes(32)).decode().rstrip("="),
        )


@pytest.fixture(autouse=True)
async def _dispose_shared_engine():
    """The app's session factory is process-wide; its connections belong to one event loop.

    A pooled connection opened in one test is handed to the next test's event loop, which has
    already closed, and the request that gets it fails with "Event loop is closed" - read by
    the caller as the database being down. Disposing after each test returns the connections
    while the loop that opened them is still alive.
    """
    yield
    from app.db.session import engine as shared_engine

    await shared_engine.dispose()


@pytest.fixture
async def db_session():
    engine = create_async_engine(TEST_DATABASE_URL, future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    # Drop the schema on a connection nobody else has used. On SQLite the engine is a private
    # in-memory database, so this never mattered; on PostgreSQL a pooled connection can come
    # back still carrying the transaction a request left open, and DDL on it fails with
    # "cannot use Connection.transaction() in a manually started transaction".
    await engine.dispose()
    cleanup = create_async_engine(TEST_DATABASE_URL, future=True)
    async with cleanup.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await cleanup.dispose()


@pytest.fixture(scope="session")
def postgres_url():
    """A PostgreSQL database for the tests that are about roles, ownership and grants.

    No skip: a suite that silently omits the tests covering the append-only guarantee is a
    suite that reports green about a property it never checked. The URL comes from
    TEST_DATABASE_URL when the run has one (CI's service, or `scripts/ci.sh postgres`), and
    otherwise a temporary cluster is started from the bundled server binaries. When neither is
    possible the run fails with the reason, here, rather than three tests skipping quietly.
    """
    url = os.environ.get("TEST_DATABASE_URL", "")
    if url.startswith("postgresql"):
        yield url
        return
    try:
        import pgserver
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.fail(
            "The ownership and grant tests need PostgreSQL: set TEST_DATABASE_URL or install "
            f"the bundled server (pgserver). {exc}"
        )
    directory = Path(tempfile.mkdtemp(prefix="nexora-pg-"))
    server = pgserver.get_server(directory)
    try:
        yield server.get_uri().replace("postgresql://", "postgresql+asyncpg://", 1)
    finally:
        server.cleanup()


@pytest.fixture(scope="session")
def pg_two_roles(postgres_url):
    """Provision nexora_migrate and nexora_app on the PostgreSQL leg, as a customer has them.

    The leg used to serve as the database's owner, which is the one shape the product refuses
    to start in. Roles are created over a superuser connection here rather than skipped when
    they cannot be: a leg that cannot provision them cannot run the product's own startup.
    """
    import asyncio
    import secrets
    import string

    import asyncpg

    raw = postgres_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    parts = urlsplit(raw)
    database = parts.path.lstrip("/")

    def url_for(user: str, password: str) -> str:
        """Replace the credentials and nothing else.

        Host, port, socket directory (a `?host=/var/run/postgresql` query) and any other
        parameter are carried through: synthesising 127.0.0.1:5432 here worked only for a TCP
        server and pointed a Unix-socket install at a port nothing listens on.
        """
        host_and_port = parts.netloc.rsplit("@", 1)[-1]
        return urlunsplit(
            (
                "postgresql+asyncpg",
                f"{user}:{password}@{host_and_port}",
                parts.path,
                parts.query,
                parts.fragment,
            )
        )

    def _password() -> str:
        return "T3st" + "".join(
            secrets.choice(string.ascii_letters + string.digits) for _ in range(24)
        )

    app_password, migrate_password = _password(), _password()

    async def provision() -> None:
        connection = await asyncpg.connect(raw)
        try:
            for role, password in (
                ("nexora_migrate", migrate_password),
                ("nexora_app", app_password),
            ):
                exists = await connection.fetchval(
                    "SELECT 1 FROM pg_roles WHERE rolname = $1", role
                )
                statement = (
                    f"ALTER ROLE {role} WITH LOGIN PASSWORD '{password}'"
                    if exists
                    else f"CREATE ROLE {role} LOGIN PASSWORD '{password}'"
                )
                await connection.execute(statement)
            await connection.execute(
                f'GRANT CONNECT ON DATABASE "{database}" TO nexora_migrate, nexora_app'
            )
            await connection.execute("GRANT USAGE, CREATE ON SCHEMA public TO nexora_migrate")
            await connection.execute("GRANT USAGE ON SCHEMA public TO nexora_app")
            # Tables are created by the superuser in this leg, so the defaults must be theirs
            # for nexora_app to reach rows the tests create after this fixture ran.
            await connection.execute(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nexora_app"
            )
            await connection.execute(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                "GRANT USAGE, SELECT ON SEQUENCES TO nexora_app"
            )
        finally:
            await connection.close()

    asyncio.run(provision())
    return {
        "app_url": url_for("nexora_app", app_password),
        "migrate_url": url_for("nexora_migrate", migrate_password),
        "raw": raw,
        "database": database,
    }


@pytest.fixture
async def serving_engine(pg_two_roles, db_session, monkeypatch):
    """Point the application's own session factory at nexora_app, with the schema's grants.

    A customer's app runs as the serving role, never the owner. The lifespan tests start the
    real application, so they get the real shape: no UPDATE or DELETE on the trail, and every
    other table reachable.
    """
    if db_session.get_bind().dialect.name != "postgresql":
        # SQLite has no roles: the application's own engine is already the right one there.
        yield None
        return
    import asyncpg

    connection = await asyncpg.connect(pg_two_roles["raw"])
    try:
        await connection.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO nexora_app"
        )
        await connection.execute(
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO nexora_app"
        )
        await connection.execute("REVOKE UPDATE, DELETE ON audit_logs FROM nexora_app")
        await connection.execute("REVOKE UPDATE, DELETE ON audit_chain_checkpoints FROM nexora_app")
    finally:
        await connection.close()

    import app.db.session as db_session_module

    engine = create_async_engine(pg_two_roles["app_url"], future=True)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_session_module, "engine", engine)
    monkeypatch.setattr(db_session_module, "AsyncSessionLocal", factory)
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.fixture
async def pg_session(postgres_url: str):
    """A session on a real PostgreSQL server, with the schema in place."""
    engine = create_async_engine(postgres_url, future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture
async def utf8_database(db_session: AsyncSession) -> None:
    """Skip a test that stores non-ASCII text on a server that counts bytes.

    PostgreSQL's ``varchar(n)`` counts characters only on a cluster whose ``server_encoding`` is
    UTF8. On a SQL_ASCII or LATIN1 cluster the same 118-character Arabic name is 118 bytes that
    the type still calls "too long" for a 200-character column, so a test that proves a name
    fits fails for an environment reason and the next person spends an afternoon on it - a
    cluster of exactly that shape is what produced a false "the demo seed is broken" finding.
    The rule is one fixture rather than a guard written into each test, so the next test that
    stores Arabic text inherits it. SQLite has no such rule and is skipped over.
    """
    bind = db_session.bind
    if bind is None or bind.dialect.name != "postgresql":
        return
    from sqlalchemy import text

    encoding = str((await db_session.execute(text("SHOW server_encoding"))).scalar_one())
    if encoding.upper() != "UTF8":
        pytest.skip(
            f"server_encoding is {encoding}: varchar(n) counts bytes, not characters, so a "
            "multi-byte name that fits in characters can still be too long here"
        )


@pytest.fixture
async def test_user(db_session: AsyncSession) -> User:
    user = User(
        username="admin",
        password_hash=hash_password("admin123"),
        role="platform_admin",
        is_active=True,
        must_change_password=False,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def test_client(db_session: AsyncSession, test_user: User):
    from app.main import create_app

    app = create_app()

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db

    mock_detector = MagicMock()
    mock_detector.detect.return_value = []

    mock_manager = MagicMock()
    mock_manager.is_running.return_value = False
    mock_manager.get_connection_status.return_value = "stopped"
    mock_manager.get_last_error.return_value = None
    mock_manager.active_count.return_value = 0
    mock_manager.counts_snapshot.return_value = {}
    mock_manager.inference_stats.return_value = {
        "completed": 0,
        "dropped": 0,
        "in_flight": 0,
        "max_workers": 1,
        "cameras": {},
    }
    mock_manager.health_snapshot.return_value = {
        "workers": 0,
        "worker_tasks_alive": 0,
        "cameras_running": 0,
        "alert_worker": False,
        "alert_queue_depth": 0,
        "degraded": False,
    }
    mock_manager.start = AsyncMock()
    mock_manager.stop = AsyncMock()
    mock_manager.start_camera = AsyncMock(return_value=True)
    mock_manager.stop_camera = AsyncMock(return_value=True)
    mock_manager.update_enabled_classes = MagicMock()
    mock_manager.get_latest_frame.return_value = None
    mock_manager.get_latest_frame_with_seq.return_value = (None, 0)
    mock_manager._entries = {}

    app.state.detector = mock_detector
    app.state.camera_manager = mock_manager

    session_id = await open_session(db_session, test_user)
    token = create_access_token(
        sub=str(test_user.id), token_version=test_user.token_version, session_id=session_id
    )
    media_token = create_access_token(
        sub=str(test_user.id),
        token_type="media",
        token_version=test_user.token_version,
        session_id=session_id,
    )
    headers = {"Authorization": f"Bearer {token}", **CSRF_HEADERS}

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers=headers,
        cookies={media_cookie_name(): media_token, "csrf_token": CSRF_TOKEN},
    ) as client:
        yield client


@pytest.fixture
async def anon_client(db_session: AsyncSession):
    from app.main import create_app

    app = create_app()

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers=dict(CSRF_HEADERS),
        cookies={"csrf_token": CSRF_TOKEN},
    ) as client:
        yield client


@pytest.fixture(autouse=True)
def _no_alert_retry_backoff(monkeypatch):
    """Retries stay on, the waiting between them does not.

    A failure path that waits makes the suite slow, and the wait exists for a real site (a phone
    that was offline for a second), not for a test asserting the failure. The attempts
    themselves are still exercised: the outbox row is retried on the next pass.
    """
    from app.core.config import settings

    monkeypatch.setattr(settings, "ALERT_RETRY_BACKOFF_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def controlled_camera_allowlist(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "ALLOWED_RTSP_PREFIXES", "rtsp://192.168.10.")
