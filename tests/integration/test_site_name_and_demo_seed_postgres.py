"""A site name is a plant's own name, and the demo must seed on the database we ship.

Two facts that SQLite hid: `sites.name` was `varchar(100)` and SQLite ignores the limit, so
the default suite never saw that a longer name fails on PostgreSQL; and the demo seed is run
with the real database on a real installation, where that limit is enforced.
"""

from __future__ import annotations

from sqlalchemy import select

from app.db.models import Site
from app.demo.seed import seed_demo

# A real plant name: trade name, branch, governorate, legal suffix. 118 characters.
LONG_ARABIC_NAME = (
    "شركة الرواد للصناعات البلاستيكية والنايلون — المصنع الرئيسي، المنطقة الصناعية B1، "
    "العاشر من رمضان، محافظة الشرقية، جمهورية مصر العربية"
)


async def test_a_long_arabic_site_name_is_accepted(test_client, db_session, utf8_database):
    assert len(LONG_ARABIC_NAME) > 100

    response = await test_client.post(
        "/api/v1/sites", json={"name": LONG_ARABIC_NAME, "kind": "factory"}
    )

    assert response.status_code == 201, response.text
    assert response.json()["name"] == LONG_ARABIC_NAME

    stored = (
        await db_session.execute(select(Site.name).where(Site.name == LONG_ARABIC_NAME))
    ).scalar_one_or_none()
    assert stored == LONG_ARABIC_NAME


async def test_the_demo_seed_completes_on_postgresql(db_session, tmp_path, utf8_database):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    result = await seed_demo(
        session_factory=async_sessionmaker(db_session.bind, expire_on_commit=False),
        frames_dir=tmp_path / "frames",
        app_env="dev",
    )

    assert result.sites == 2
    names = list((await db_session.execute(select(Site.name))).scalars().all())
    assert len(names) == 2
    assert all(name.strip() for name in names)
    # The demo's own longest name, measured rather than assumed.
    assert max(len(name) for name in names) > 40
