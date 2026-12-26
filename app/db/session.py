from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings

engine = create_async_engine(
    settings.DATABASE_URL,
    # echo=False افتراضيًا: كان كل استعلام يتطبع مرتين (handler الـ echo +
    # propagation للـ root logger) وبيغرق اللوج. فعّلها بـ DB_SQL_ECHO=true
    # لو محتاج تشخّص استعلامات SQL.
    echo=settings.DB_SQL_ECHO,
    future=True,
    # Sized for the smallest box we ship to, not for a workstation. SQLite ignores both.
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_recycle=1800,
    pool_pre_ping=True,
)

# ✅ SQLite بيتجاهل الـ Foreign Key constraints تمامًا افتراضيًا (لازم تتفعل
# يدويًا لكل اتصال). من غير السطر ده، حذف كاميرا كان بيسيب مخالفات "يتيمة"
# في جدول violations بتأشر على camera_id بقى مش موجود، رغم إننا حطينا
# ondelete="CASCADE" في الموديل — لأن الداتابيز نفسها مش شغالة بالـ constraint.
if engine.sync_engine.dialect.name == "sqlite":

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record) -> None:  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


def migration_database_url() -> str:
    """The URL migrations run as: the migration role when one is configured.

    The serving role reads and writes rows; the migration role owns the schema. Splitting them
    means the process that answers requests cannot drop the table it is reading.
    """
    return settings.MIGRATION_DATABASE_URL or settings.DATABASE_URL


async def assert_database_encoding_is_utf8(db) -> None:
    """Refuse a cluster whose varchar(n) counts bytes.

    Site names, zone names and the demo's Arabic data live in ``varchar(n)`` columns, and on a
    cluster whose ``server_encoding`` is not UTF8, ``n`` counts bytes: a 200-character Arabic
    site name does not fit in ``varchar(200)`` there, so the product accepts a name in the API
    and then rejects or truncates it at the database. That is a product decision made once,
    here, instead of a test that skips on the clusters where it would fail.
    """
    from sqlalchemy import text

    if db.get_bind().dialect.name != "postgresql":
        return
    encoding = (await db.execute(text("SHOW server_encoding"))).scalar() or ""
    if encoding.upper().replace("-", "") != "UTF8":
        raise RuntimeError(
            f"This database's server_encoding is {encoding}. Nexora stores Arabic names in "
            "varchar(n) columns, and on a non-UTF8 cluster n counts bytes, so a valid name is "
            "rejected or truncated. Create the database with ENCODING 'UTF8' (for example "
            "`createdb -E UTF8 -T template0 <name>`) and migrate again."
        )


class SqliteInProduction(RuntimeError):
    """A production installation whose database is a file inside its own container."""


def production_database_refusal(app_env: str, url: str, allow_sqlite: bool) -> str | None:
    """Why a production start on this URL is refused, or None when it is allowed.

    A compose install keeps its database in the `db` service. A SQLite URL in production puts it
    in the app container's writable layer instead, which docker deletes when the container is
    recreated - and the installer shipped one for a while, so a site could have run for weeks
    and lost every violation on its next restart. The refusal names the file so the mistake is
    visible before anybody relies on the record.
    """
    if app_env != "prod" or allow_sqlite:
        return None
    if not url.startswith("sqlite"):
        return None
    parsed = make_url(url)
    target = parsed.database or ""
    if target and target != ":memory:":
        target = str(Path(target).resolve())
    return (
        f"APP_ENV=prod with a SQLite database ({target or 'in memory'}): that file lives inside "
        "the container, so every violation the site recorded is lost the next time the container "
        "is recreated. Point DATABASE_URL at the PostgreSQL service (docs/INSTALL_KIT_AR.md, the "
        "compose section), or set ALLOW_SQLITE_IN_PRODUCTION=true if this installation really "
        "keeps its database in a file you back up yourself."
    )


def assert_production_database() -> None:
    """Refuse to serve production from a database that will not survive a restart."""
    for url in (settings.DATABASE_URL, migration_database_url()):
        refusal = production_database_refusal(
            settings.APP_ENV, url, settings.ALLOW_SQLITE_IN_PRODUCTION
        )
        if refusal:
            raise SqliteInProduction(refusal)


def to_sync_url(url: str) -> str:
    """Alembic needs a synchronous driver for the same database."""
    if url.startswith("sqlite+aiosqlite"):
        return url.replace("sqlite+aiosqlite", "sqlite", 1)
    if url.startswith("postgresql+asyncpg"):
        return url.replace("postgresql+asyncpg", "postgresql+psycopg2", 1)
    if url.startswith("mssql+aioodbc"):
        return url.replace("mssql+aioodbc", "mssql+pyodbc", 1)
    return url


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    """Verify the schema the migrations applied is the one this build expects.

    The application no longer creates tables: a deployment applies the migrations with the
    migration role, and the application's own role only reads and writes rows. A role that can
    create a table can also drop one, which is not a right the serving process needs.

    What this does instead is compare the version the database reports with the head this
    build ships, and refuse to start when they differ. A container that boots against an old
    schema and fails later on a missing column is worse than one that refuses to boot.
    """
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import text

    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    expected = ScriptDirectory.from_config(config).get_current_head()
    async with engine.connect() as conn:
        try:
            current = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        except Exception:
            # A database with no version table has never been migrated. In production that is
            # a refusal; in development and tests the schema comes from the models, and a
            # refusal there would only make the local loop harder than the deployment.
            if settings.APP_ENV == "prod":
                raise RuntimeError(
                    "the database has no migration history: run `alembic upgrade head` with "
                    "the migration role before starting the application"
                ) from None
            return
    if current != expected:
        raise RuntimeError(
            f"database schema is at {current or 'no revision'} but this build expects "
            f"{expected}: run `alembic upgrade head` with the migration role before starting"
        )
