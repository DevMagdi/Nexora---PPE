"""A database outage must read as an outage, not as a logged-out supervisor.

Yesterday's failure run stopped PostgreSQL: `/ready` answered 503 honestly, but every
authenticated endpoint failed out of the session lookup, and a client that reads a failed
session check as "you are logged out" put the supervisor in front of a login form while the
site was running. These are the two cases that must stay distinct: the database being
unreachable, and the credential being bad.
"""

from __future__ import annotations

import os
import socket
import time

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.auth import create_access_token
from app.db.session import get_db
from tests.conftest import CSRF_HEADERS

# One read that needs a session row, one that needs the user, one that needs neither but is
# still an authenticated route: every one of them goes through the same lookup.
AUTHENTICATED_PATHS = (
    "/api/v1/cameras",
    "/api/v1/camera-health/events",
    "/api/v1/auth/me",
)


def _unused_port() -> int:
    """A real loopback port with nothing listening on it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
async def outage_client():
    """A client whose requests really try PostgreSQL, on a port no server answers on.

    Not a mock: the driver opens a socket, the kernel refuses it, and the failure travels up
    exactly as it does when the database service is stopped.
    """
    url = f"postgresql+asyncpg://sandbox@127.0.0.1:{_unused_port()}/nexora"
    engine = create_async_engine(url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    from app.main import create_app

    app = create_app()

    async def unreachable_database():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = unreachable_database
    token = create_access_token(sub="1", token_version=0, session_id="outage")
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}", **CSRF_HEADERS},
        ) as client:
            yield client
    finally:
        await engine.dispose()


@pytest.mark.parametrize("path", AUTHENTICATED_PATHS)
async def test_a_database_outage_is_answered_as_503_not_as_a_lost_session(outage_client, path):
    response = await outage_client.get(path)

    assert response.status_code == 503, response.text
    body = response.json()
    assert body["database"] == "down"
    assert body["status"] == "unavailable"
    assert "unavailable" in body["detail"]
    # The credential was never judged, so nothing here may read as a refusal of it.
    assert "authentication" not in response.text.lower()
    assert response.headers["retry-after"] == "5"


async def test_a_bad_token_is_still_401_while_the_database_is_up(test_client):
    response = await test_client.get(
        "/api/v1/cameras", headers={"Authorization": "Bearer not-a-token"}
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid authentication credentials"


async def test_a_reachable_database_and_a_good_credential_are_unaffected(test_client):
    """The outage handler must not touch an ordinary request."""
    response = await test_client.get("/api/v1/cameras")

    assert response.status_code == 200, response.text


@pytest.fixture
async def saturated_client():
    """A client whose own connection pool holds one connection, already taken.

    A real PostgreSQL that is up and answering; what is exhausted is this process's pool, and
    the request must be told "busy", not "down" - a client told the store is gone retries into
    a pool that is about to free a connection a second later.
    """
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url, pool_size=1, max_overflow=0, pool_timeout=0.05)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    held = sessions()

    from app.main import create_app

    app = create_app()

    async def busy_database():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = busy_database
    token = create_access_token(sub="1", token_version=0, session_id="busy")
    try:
        # Take the only connection and keep it.
        await held.execute(text("SELECT 1"))
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}", **CSRF_HEADERS},
        ) as client:
            yield client
    finally:
        await held.close()
        await engine.dispose()


async def test_an_exhausted_pool_is_answered_as_busy_not_as_down(saturated_client):
    response = await saturated_client.get("/api/v1/cameras")

    assert response.status_code == 503, response.text
    body = response.json()
    assert body["database"] == "saturated"
    assert body["status"] == "busy"
    assert "busy" in body["detail"]
    assert response.headers["retry-after"] == "1"


@pytest.fixture
async def outage_anonymous_client():
    """The same unreachable database, and no credential at all.

    This is the shape a probe or a bookmarked tab arrives in during an outage: no cookie, no
    bearer token, nothing for the server to judge. It used to be answered 401, which says the
    credential was rejected - a thing that never happened.
    """
    url = f"postgresql+asyncpg://sandbox@127.0.0.1:{_unused_port()}/nexora"
    engine = create_async_engine(url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    from app.main import create_app

    app = create_app()

    async def unreachable_database():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = unreachable_database
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    finally:
        await engine.dispose()


@pytest.mark.parametrize("path", AUTHENTICATED_PATHS)
async def test_no_credential_during_an_outage_is_an_outage_not_a_bad_login(
    outage_anonymous_client, path
):
    response = await outage_anonymous_client.get(path)

    assert response.status_code == 503, response.text
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["database"] == "down"
    # The same answer the rest of the outage path gives, including how long to wait.
    assert response.headers["Retry-After"] == "5"


async def test_no_credential_against_a_working_database_is_still_401(anon_client):
    """The outage answer must not swallow a request that simply forgot to authenticate."""
    response = await anon_client.get("/api/v1/cameras")

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid authentication credentials"


@pytest.fixture
async def starved_pool_client():
    """A working database whose pool has no free connection.

    Saturation is not an outage, but it must not turn an unauthenticated request into a
    thirty-second wait either: the probe that decides 503-versus-401 has to be bounded, and
    the bound has to be answered as saturation rather than escaping as a 500.
    """
    engine = create_async_engine(
        os.environ["DATABASE_URL"], pool_size=1, max_overflow=0, pool_timeout=30
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    from app.main import create_app

    app = create_app()

    async def starved():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = starved
    try:
        async with engine.connect() as held:
            await held.execute(text("SELECT 1"))
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                yield client
    finally:
        await engine.dispose()


async def test_a_saturated_pool_is_answered_promptly_as_busy(starved_pool_client):
    started = time.monotonic()
    response = await starved_pool_client.get("/api/v1/cameras")
    elapsed = time.monotonic() - started

    assert response.status_code == 503, response.text
    body = response.json()
    assert body["status"] == "busy"
    assert body["database"] == "saturated"
    # Bounded by the probe, not by the pool's thirty-second timeout.
    assert elapsed < 10, elapsed


async def test_a_bogus_token_against_a_working_database_is_still_401(test_client):
    """The probe must not turn a real credential failure into an outage."""
    response = await test_client.get(
        "/api/v1/cameras", headers={"Authorization": "Bearer not-a-jwt"}
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid authentication credentials"
