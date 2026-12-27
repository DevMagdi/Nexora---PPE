"""When the database is unreachable, say so instead of blaming the credential.

A stopped database used to leave every authenticated endpoint answering 500, and a client
that reads a failed session check as "you are logged out" put the supervisor in front of a
login form while the site was running and the database was down. The request never got as far
as judging the credential, so 401 is a lie about what happened. The honest answer is the one
`/ready` already gives: 503, naming the dependency that is down.

One case is accepted by type rather than by frame: ``DatabaseNotAnswering`` is raised by a
caller that owns its own bound and has no driver exception to hand, so it carries no database
frame by construction. Its traceback is also why the suite disposes the app's engine between
tests: a pooled connection opened in one event loop and used in the next fails with "Event loop
is closed", which this classifier reads as the database being down - harmless in a process that
keeps one loop for the life of its engine, and a lie in a suite that makes a new loop per test.

The classifier reads the traceback, not only the exception type. asyncpg lets the operating
system's own ``ConnectionRefusedError`` through untouched when it cannot open a socket, and
the same class comes out of a mail server or a webhook client; what separates them is where
the failure happened. A connection-class error raised inside the database driver is the
database being unreachable, and nothing else here is.
"""

from __future__ import annotations

import re
import socket
from collections.abc import Iterator

import sqlalchemy.exc as sqlalchemy_errors

# What the API says. It names the dependency and the fact that nothing was done, because a
# caller that retries must know the request was not half-applied.
UNAVAILABLE_DETAIL = (
    "The database is unavailable, so this request was not processed. "
    "Nothing was changed; try again shortly."
)
RETRY_AFTER_SECONDS = 5
# A read the database answered but could not serve: the table is not there, or the role the API
# runs as has no grant on it. Nothing was changed and nothing is down, so the sentence says what
# an operator has to fix rather than blaming the request or the network.
UNAVAILABLE_READ_DETAIL = (
    "The database is answering, but it could not serve this read: a table it needs is missing "
    "or the role this API runs as has no privilege on it. Nothing was changed; this clears "
    "when the table or the grant is restored, without a restart."
)
# A refused write is the same state on a different kind of statement, and a sentence that calls
# it a read tells an operator the wrong thing about the request they just made.
UNAVAILABLE_WRITE_DETAIL = (
    "The database is answering, but it refused this write: a table it needs is missing or the "
    "role this API runs as has no privilege on it. Nothing was written; this clears when the "
    "table or the grant is restored, without a restart."
)


def unavailable_detail(method: str) -> str:
    """The sentence for this request: a read or a write, because the two are not the same claim."""
    if method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return UNAVAILABLE_READ_DETAIL
    return UNAVAILABLE_WRITE_DETAIL


# A pool with no free connection is a different fact from a database that is not there, and
# it clears in seconds: the client is told to come back, not that the store is gone.
SATURATED_DETAIL = (
    "The database is reachable but every connection is busy, so this request was not "
    "processed. Nothing was changed; try again in a moment."
)
SATURATED_RETRY_AFTER_SECONDS = 1

# Where a connection-class failure has to have happened for it to be the database's fault.
_DATABASE_MODULES = frozenset(
    {
        "asyncpg",
        "sqlalchemy",
        "aiosqlite",
        "sqlite3",
        "psycopg2",
        "psycopg",
        "pyodbc",
        "aioodbc",
    }
)

# The classes an unreachable database arrives as, before any driver wraps it.
_CONNECTION_CLASSES: tuple[type[BaseException], ...] = (
    ConnectionError,  # refused, reset, aborted, broken pipe
    TimeoutError,  # a connect that never answered
    socket.gaierror,  # the host name did not resolve
    # A unix-socket URL is the ordinary way to reach a database on the same host, and a stopped
    # server takes the socket file with it: the driver opens a path that is no longer there and
    # raises this. It reached the client as 500 "Internal Server Error", which is the same lie
    # as 401 - the database is down, and the answer says nothing of the sort.
    FileNotFoundError,
    NotADirectoryError,
    PermissionError,
)

# asyncpg names its own connection failures; the class name is what carries the meaning, and
# a statement that was cancelled is deliberately not in this set.
_ASYNCPG_CONNECTION_NAMES = frozenset(
    {
        "CannotConnectNowError",
        "TooManyConnectionsError",
    }
)


class DatabaseNotAnswering(TimeoutError):
    """The connection was made but the database did not answer within the bound.

    Raised by a caller that owns its own bound - the authentication probe - and therefore has
    no driver exception to hand. It is a real TimeoutError so the handler's registered classes
    catch it, and ``database_unreachable`` accepts it by type: a synthetic exception carries
    only the frames of the code that raised it, and reading that absence as "not the database"
    turned a 503 into a 500.
    """


def _chain(exc: BaseException) -> Iterator[BaseException]:
    """The exception and everything that caused it, each once."""
    seen: set[int] = set()
    link: BaseException | None = exc
    while link is not None and id(link) not in seen:
        seen.add(id(link))
        yield link
        link = link.__cause__ or link.__context__


def _is_connection_class(link: BaseException) -> bool:
    if isinstance(link, _CONNECTION_CLASSES):
        return True
    module = type(link).__module__
    if not module.startswith("asyncpg"):
        return False
    name = type(link).__name__
    return "Connection" in name or name in _ASYNCPG_CONNECTION_NAMES


def _raised_inside_database(exc: BaseException) -> bool:
    traceback = exc.__traceback__
    while traceback is not None:
        module = traceback.tb_frame.f_globals.get("__name__", "")
        if module.split(".", 1)[0] in _DATABASE_MODULES:
            return True
        traceback = traceback.tb_next
    return False


def database_unreachable(exc: BaseException) -> bool:
    """True when this failure is the database not being reachable.

    A statement that timed out does not count: it reached the database, which answered. A
    pool checkout timeout does not count either - see ``database_saturated`` - because a
    healthy database with every connection busy looks exactly the same from here, and calling
    that "down" sends a client to retry into a saturated pool.
    """
    if isinstance(exc, DatabaseNotAnswering):
        return True
    if isinstance(exc, sqlalchemy_errors.TimeoutError):
        return False
    if not any(_is_connection_class(link) for link in _chain(exc)):
        return False
    return _raised_inside_database(exc)


def database_refused_statement(exc: BaseException) -> bool:
    """True when the database answered by refusing: this role may not run the statement.

    sqlstate 42501 is insufficient_privilege. It is not an outage - the database is up and
    answering - and it is not the caller's credential either: the API's own database role is
    missing a grant, which is an operator's fix and clears without a restart.
    """
    original = getattr(exc, "orig", None)
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    return sqlstate == "42501"


def database_saturated(exc: BaseException) -> bool:
    """True when the pool had no connection to hand out in time.

    ``sqlalchemy.exc.TimeoutError`` is raised for exactly that and nothing else. The database
    may be perfectly healthy - it is this process's own pool that is full - so the answer says
    busy, not down.
    """
    return isinstance(exc, sqlalchemy_errors.TimeoutError)


def _sqlstate(exc: BaseException) -> str | None:
    original = getattr(exc, "orig", None)
    return getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)


# The two ways a statement the database answered is still a read this API cannot serve, and the
# reason each one reports. Both are PostgreSQL's own sqlstates: 42501 insufficient_privilege and
# 42P01 undefined_table. On SQLite a missing table arrives as an OperationalError with "no such
# table" and no sqlstate, so it is not classified here and stays the 500 it was - the deployment
# profiles that run SQLite are development and the test suite, and guessing at a backend's message
# text is how a classifier starts lying about a different failure.
_UNREADABLE_REASONS = {"42501": "permission_denied", "42P01": "relation_missing"}

# The console names a read in its own vocabulary (`cameras`, `violations`, ...) and reads that
# name out of a 503 body to say which card is affected. The driver's message names a relation;
# this is the only place the two vocabularies meet.
_READ_RESOURCES = {
    "cameras": "cameras",
    "camera_zones": "cameras",
    "sites": "sites",
    "violations": "violations",
    "alert_logs": "alert-failures",
    "alert_sound_settings": "alert-sounds",
    "users": "users",
}

_RELATION_IN_MESSAGE = re.compile(
    r"(?:relation|table|view)\s+\"?([a-zA-Z_][\w.]*)\"?\s+(?:does not exist|permission denied)"
    r"|permission denied for (?:table|relation|view)\s+([a-zA-Z_][\w.]*)",
    re.IGNORECASE,
)


def database_cannot_read(exc: BaseException) -> bool:
    """True when the database answered, and could not serve this read.

    A revoked grant and a missing relation reach the client as 500 on every endpoint that has
    no guard of its own, which tells an operator that the console is broken instead of that one
    table cannot be read. They are states - the database is up, nothing was changed, and both
    clear without a restart once the grant or the table is restored - so the answer is the one
    ``/ready`` already gives: 503, naming the read.

    The two sqlstates are PostgreSQL's. A missing table on another backend is not classified
    here (see ``_UNREADABLE_REASONS``), so it keeps whatever answer it had.
    """
    return _sqlstate(exc) in _UNREADABLE_REASONS


def unreadable_reason(exc: BaseException) -> str | None:
    """The reason this read could not be served, in the vocabulary the console speaks.

    One word per state: a role without the privilege is ``permission_denied``, a table that is
    not there is ``relation_missing``. The console prints a different sentence for each, and a
    single generic word for both made the same state read as two different problems depending
    on which endpoint answered.
    """
    return _UNREADABLE_REASONS.get(_sqlstate(exc) or "")


def unreadable_resource(exc: BaseException) -> str | None:
    """The console's name for the read that failed, when the driver says which relation it was.

    None when the message does not name one: the answer is still 503, it just cannot say which
    card is affected, and guessing a resource would put a diagnosis on the wrong table.
    """
    original = getattr(exc, "orig", None)
    for candidate in (str(original or ""), str(exc)):
        match = _RELATION_IN_MESSAGE.search(candidate)
        if match:
            relation = (match.group(1) or match.group(2) or "").split(".")[-1].strip('"').lower()
            return _READ_RESOURCES.get(relation)
    return None


__all__ = [
    "DatabaseNotAnswering",
    "RETRY_AFTER_SECONDS",
    "SATURATED_DETAIL",
    "SATURATED_RETRY_AFTER_SECONDS",
    "UNAVAILABLE_DETAIL",
    "UNAVAILABLE_READ_DETAIL",
    "UNAVAILABLE_WRITE_DETAIL",
    "database_cannot_read",
    "database_refused_statement",
    "database_saturated",
    "database_unreachable",
    "unavailable_detail",
    "unreadable_reason",
    "unreadable_resource",
]
