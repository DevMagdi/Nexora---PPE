"""The probe that decides 503 from 401 names the state it actually knows.

A connection that cannot be acquired in time and a query that gets no answer are different
facts. Reporting both as "saturated" was wrong during pool warm-up, when a cold first
connection takes longer than the bound and nothing is saturated at all.
"""

from __future__ import annotations

import asyncio

import sqlalchemy.exc as sqlalchemy_errors

from app.core import auth
from app.db.availability import DatabaseNotAnswering


class _Pool:
    def __init__(self, checked_out: int, size: int, checked_in: int | None = None) -> None:
        self._checked_out, self._size = checked_out, size
        self._checked_in = max(0, size - checked_out) if checked_in is None else checked_in

    def checkedout(self) -> int:
        return self._checked_out

    def checkedin(self) -> int:
        return self._checked_in

    def size(self) -> int:
        return self._size


class _Bind:
    def __init__(self, pool: _Pool) -> None:
        self.pool = pool


class _StalledSession:
    """A session whose connection never arrives."""

    def __init__(self, pool: _Pool) -> None:
        self.bind = _Bind(pool)

    async def connection(self):
        await asyncio.sleep(3600)


class _SlowQuerySession:
    """A session that gets a connection and then never gets an answer."""

    def __init__(self) -> None:
        self.bind = _Bind(_Pool(0, 5, checked_in=5))

    async def connection(self):
        return object()

    async def execute(self, _statement):
        await asyncio.sleep(3600)


async def test_a_busy_pool_is_reported_as_busy(monkeypatch):
    monkeypatch.setattr(auth, "PROBE_TIMEOUT_SECONDS", 0.05)
    session = _StalledSession(_Pool(checked_out=1, size=1, checked_in=0))

    failure = await auth._database_failure(session)

    assert isinstance(failure, sqlalchemy_errors.TimeoutError)


async def test_a_cold_connection_is_not_called_saturated(monkeypatch):
    """The pool has free connections; the stall is not saturation and must not claim to be."""
    monkeypatch.setattr(auth, "PROBE_TIMEOUT_SECONDS", 0.05)
    session = _StalledSession(_Pool(checked_out=0, size=5, checked_in=5))

    failure = await auth._database_failure(session)

    assert isinstance(failure, DatabaseNotAnswering)
    assert not isinstance(failure, sqlalchemy_errors.TimeoutError)


async def test_a_query_that_never_answers_is_not_called_saturated(monkeypatch):
    monkeypatch.setattr(auth, "PROBE_TIMEOUT_SECONDS", 0.05)

    failure = await auth._database_failure(_SlowQuerySession())

    assert isinstance(failure, DatabaseNotAnswering)
    assert not isinstance(failure, sqlalchemy_errors.TimeoutError)


async def test_the_not_answering_answer_reaches_the_client_as_503(monkeypatch):
    """The classifier must accept the marker: a synthetic exception has no database frame.

    Without that, the handler re-raises and a slow or cold database answers 500 - the defect
    the probe exists to prevent, reintroduced by the shape of the exception.
    """
    from httpx import ASGITransport, AsyncClient

    from app.core import auth as auth_module
    from app.db.session import get_db
    from app.main import create_app

    monkeypatch.setattr(auth_module, "PROBE_TIMEOUT_SECONDS", 0.05)

    class _Pool:
        def checkedin(self):
            return 3

        def checkedout(self):
            return 0

        def size(self):
            return 5

    class _Session:
        bind = type("Bind", (), {"pool": _Pool()})()

        async def connection(self):
            await asyncio.sleep(3600)

    app = create_app()

    async def stalling():
        yield _Session()

    app.dependency_overrides[get_db] = stalling
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/cameras")

    assert response.status_code == 503, response.text
    body = response.json()
    assert body["database"] == "down"
    assert body["status"] == "unavailable"
