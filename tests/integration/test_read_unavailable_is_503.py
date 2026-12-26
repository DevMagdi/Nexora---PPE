"""A read the database cannot serve is 503 naming the read, not a 500.

The QA round reproduced this on a running stack: the API role lost SELECT on cameras, `/ready`
answered 503 with `"cameras": "unavailable"` and recovered on its own, while the reads the
console opens with answered 500 - the console showed "internal error" where it has a
"service unavailable" path with a retry. The same happened for a relation that is not there at
all, which is the state a half-migrated install is in.

The fix is one place, not a guard per endpoint: the outage handler already classifies a database
failure before it answers, so the two states where the database is up and refuses the read
(insufficient privilege 42501, undefined relation 42P01) are classified there and answered once.

Before this commit every path below raised DBAPIError out of the app, which is the 500.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import DBAPIError

from app.db.availability import database_cannot_read, unreadable_reason, unreadable_resource
from app.db.session import get_db


class _DriverError(Exception):
    def __init__(self, message: str, sqlstate: str) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


class _RefusingCameras:
    """A session whose statements that touch cameras fail the way a refused read fails."""

    def __init__(self, session, sqlstate: str, message: str) -> None:
        self._session = session
        self._sqlstate = sqlstate
        self._message = message

    async def execute(self, statement, *args, **kwargs):
        if "cameras" in str(statement).lower():
            raise DBAPIError(str(statement), {}, _DriverError(self._message, self._sqlstate))
        return await self._session.execute(statement, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._session, name)


# The reads the console opens with, and the ones that answered 500 while /ready said the same
# table was unreadable.
READS = [
    "/api/v1/dashboard?range=24h",
    "/api/v1/violations",
    "/api/v1/violations/queue",
    "/api/v1/cameras",
    "/api/v1/alerts/failures",
    "/api/v1/alert-sounds",
]

REFUSALS = [
    ("42501", "permission denied for table cameras", "permission_denied"),
    ("42P01", 'relation "cameras" does not exist', "relation_missing"),
]


@pytest.fixture
def refusing(test_client, db_session):
    app = test_client._transport.app

    def install(sqlstate: str, message: str) -> None:
        async def override():
            yield _RefusingCameras(db_session, sqlstate, message)

        app.dependency_overrides[get_db] = override

    return install


@pytest.mark.parametrize(("sqlstate", "message", "reason"), REFUSALS)
@pytest.mark.parametrize("path", READS)
async def test_a_read_the_database_refuses_is_503_naming_the_read(
    test_client, refusing, path, sqlstate, message, reason
):
    refusing(sqlstate, message)
    response = await test_client.get(path)

    assert response.status_code == 503, response.text
    body = response.json()
    assert body["status"] == "unavailable"
    # One word per state, and the same word whichever endpoint answered: the console prints a
    # different sentence for a role without the privilege and for a table that is not there.
    assert body["reason"] == reason
    assert body["database"] == "ok"
    assert body["cameras"] == "unavailable"
    assert response.headers["Retry-After"] == "5"
    # The console reads this sentence, so it says what an operator has to do and that nothing
    # was changed - not that the request was bad. The camera list's own guard answers the
    # privilege case with a richer sentence about the grant, which is the same state.
    assert "could not serve this read" in body["detail"] or "lacks" in body["detail"]
    # Exactly these keys, so the console's parser has one shape to read. A new key added here
    # without the console test beside readFailure.ts is how "status" became the resource once.
    assert set(body) == {"detail", "status", "database", "reason", "cameras"}


async def test_a_refused_write_is_described_as_a_write(test_client, refusing):
    """The same state on a different kind of statement, said as what it is."""
    refusing("42501", "permission denied for table cameras")
    response = await test_client.post("/api/v1/cameras/1/start")
    assert response.status_code == 503, response.text
    body = response.json()
    assert body["reason"] == "permission_denied"
    assert "refused this write" in body["detail"]
    assert "Nothing was written" in body["detail"]
    assert "read" not in body["detail"].split("this")[1][:20]


async def test_the_classifier_reads_both_states_and_names_the_relation():
    refused = DBAPIError(
        "SELECT cameras.id FROM cameras",
        {},
        _DriverError("permission denied for table cameras", "42501"),
    )
    missing = DBAPIError(
        "SELECT cameras.id FROM cameras",
        {},
        _DriverError('relation "cameras" does not exist', "42P01"),
    )
    assert database_cannot_read(refused) and database_cannot_read(missing)
    assert unreadable_reason(refused) == "permission_denied"
    assert unreadable_reason(missing) == "relation_missing"
    assert unreadable_resource(refused) == "cameras"
    assert unreadable_resource(missing) == "cameras"
    # An unknown relation is not guessed at: the answer is still 503, it just cannot name a card.
    unknown = DBAPIError(
        "SELECT x FROM some_other_table", {}, _DriverError('relation "zzz" does not exist', "42P01")
    )
    assert database_cannot_read(unknown)
    assert unreadable_resource(unknown) is None


async def test_a_failure_that_is_not_the_database_still_raises(test_client, db_session):
    """The handler classifies before it answers: anything else stays the error it was."""
    from app.main import create_app

    app = create_app()
    handler = app.exception_handlers[DBAPIError]

    class _Request:
        method = "GET"
        url = type("Url", (), {"path": "/api/v1/cameras"})()

    with pytest.raises(DBAPIError):
        await handler(_Request(), DBAPIError("SELECT 1", {}, _DriverError("boom", "XX000")))
