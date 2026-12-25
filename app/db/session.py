from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

from sqlalchemy import event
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
