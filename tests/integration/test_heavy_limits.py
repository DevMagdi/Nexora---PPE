"""Per-account limits on the expensive reads and the inference calls.

The key is the account, not the address: a plant's staff share one address, and one person's
four open tabs must not count as four different callers. The limits are generous enough for a
person working and tight enough that a loop cannot fill the disk or the model queue.
"""

from __future__ import annotations

from app.core.rate_limit import heavy_limiter


async def test_an_export_loop_is_stopped_after_ten(test_client, db_session):
    from tests.support import auth_headers

    await heavy_limiter("violations.export", 10).reset()

    from app.core.auth import hash_password
    from app.db.models import Site, User

    site = Site(name="Limit Site", kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    user = User(
        username="limit-hse",
        # The export needs the export_data capability, which the HSE manager holds and the
        # officer does not; the officer is a zone-scoped role and would be refused here.
        role="hse_manager",
        site_id=site.id,
        password_hash=hash_password("StrongPass!2026-Local"),
        is_active=True,
        must_change_password=False,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    headers = await auth_headers(db_session, user)

    statuses = []
    for _ in range(12):
        response = await test_client.get(
            f"/api/v1/violations/export?site_id={site.id}", headers=headers
        )
        statuses.append(response.status_code)

    assert statuses[:10] == [200] * 10
    assert statuses[10] == 429
    assert response.headers.get("Retry-After")


async def test_the_limiter_counts_per_account_not_per_address():
    limiter = heavy_limiter("test-per-account", limit=2, window_seconds=60)
    assert await limiter.check("1") is None
    assert await limiter.check("1") is None
    assert await limiter.check("1") is not None
    # A different account on the same address is a different key and keeps its own window.
    assert await limiter.check("2") is None
