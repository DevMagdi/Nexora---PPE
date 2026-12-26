"""A camera list the database refuses is a state, not a 500.

The QA pass reproduced this honestly: the API running as a role with SELECT revoked on
cameras. `/ready` answered 503 with "cameras": "unavailable" and recovered on its own once the
grant came back, while `/api/v1/cameras` handed the site administrator a 500 and the console
showed an error card. The two surfaces answer the same question and must not disagree.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import DBAPIError


class _PrivilegeError(Exception):
    sqlstate = "42501"


class _RefusingSession:
    async def execute(self, _statement):
        raise DBAPIError(
            "SELECT cameras.id, cameras.name FROM cameras JOIN sites ON sites.id = cameras.site_id",
            {},
            _PrivilegeError("permission denied for table cameras"),
        )


class _Request:
    """Enough of a request for the handler: it answers before it asks for the manager."""

    app = type("App", (), {"state": type("State", (), {})()})()


async def test_a_refused_camera_list_is_reported_as_unavailable_not_raised():
    from app.api.routes.cameras import list_cameras

    class User:
        site_id = None
        role = "site_admin"
        portfolio = None
        zone = None

    response = await list_cameras(request=_Request(), db=_RefusingSession(), user=User())

    assert response.status_code == 503
    body = __import__("json").loads(response.body)
    assert body["cameras"] == "unavailable"
    assert body["reason"] == "permission_denied"
    assert "lacks a privilege the query needs on cameras" in body["detail"]
    assert response.headers["Retry-After"] == "5"


async def test_a_failure_that_is_not_a_refusal_still_raises():
    """An unreachable database is the outage handler's answer, not this one."""
    from app.api.routes.cameras import list_cameras

    class Unreachable(Exception):
        sqlstate = None

    class BrokenSession:
        async def execute(self, _statement):
            raise DBAPIError("SELECT cameras ...", {}, Unreachable("connection refused"))

    class User:
        site_id = None
        role = "site_admin"
        portfolio = None
        zone = None

    with pytest.raises(DBAPIError):
        await list_cameras(request=_Request(), db=BrokenSession(), user=User())
