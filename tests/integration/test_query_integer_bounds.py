"""An oversized integer is a 422, not a 500 from the driver.

The audit that prompted this file: ``?camera_id=999999999999999999999999`` reached asyncpg,
raised DataError, and the log printed the statement and its parameters. Every integer a client
supplies is bounded at the schema edge.
"""

from __future__ import annotations

import pytest

HUGE = 999999999999999999999999

CASES = [
    f"/api/v1/violations?camera_id={HUGE}",
    f"/api/v1/violations?site_id={HUGE}",
    f"/api/v1/violations?page={HUGE}",
    f"/api/v1/violations?page_size={HUGE}",
    f"/api/v1/violations/queue?site_id={HUGE}",
    f"/api/v1/dashboard?site_id={HUGE}",
    f"/api/v1/reports/shift?site_id={HUGE}&day=2026-12-01",
    f"/api/v1/reports/head-states/export?site_id={HUGE}&day=2026-12-01",
    f"/api/v1/auth/audit-log?page={HUGE}",
    f"/api/v1/auth/audit-log?page_size={HUGE}",
]


@pytest.mark.parametrize("url", CASES)
async def test_oversized_integer_is_refused_before_the_database(test_client, url):
    response = await test_client.get(url)
    assert response.status_code == 422, (url, response.status_code, response.text)
