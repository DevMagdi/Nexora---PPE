"""An oversized integer in a path is a 422, not a 500 from the driver.

The query-parameter fix bounded what a client puts after '?'; the same value in a path reached
asyncpg, raised DataError, and printed the statement and its parameters into the log.
"""

from __future__ import annotations

import pytest

HUGE = 999999999999999999999999

CASES = [
    ("GET", f"/api/v1/cameras/{HUGE}"),
    ("GET", f"/api/v1/cameras/{HUGE}/zones"),
    ("GET", f"/api/v1/cameras/{HUGE}/health"),
    ("GET", f"/api/v1/violations/{HUGE}"),
    ("DELETE", f"/api/v1/sites/{HUGE}"),
    ("POST", f"/api/v1/camera-health/events/{HUGE}/acknowledge"),
    ("POST", f"/api/v1/auth/users/{HUGE}/reset-password"),
    # DbId is ge=1, so zero and negative ids are 422 at the edge where they used to be 404.
    ("GET", "/api/v1/cameras/0"),
    ("GET", "/api/v1/cameras/-1"),
    ("GET", "/api/v1/violations/0"),
]


@pytest.mark.parametrize(("method", "url"), CASES)
async def test_an_oversized_path_id_is_refused_before_the_database(test_client, method, url):
    response = await test_client.request(method, url)
    assert response.status_code == 422, (method, url, response.status_code, response.text)
