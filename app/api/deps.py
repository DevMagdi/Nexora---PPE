from __future__ import annotations

from typing import Annotated

from fastapi import HTTPException, Path, Request
from sqlalchemy import and_, false, func, or_, select

from app.camera.manager import CameraManager
from app.core.roles import requires_portfolio, requires_zone
from app.db.models import Camera, Site, User, Violation

# Every integer a client puts in a path is bounded at the edge, the same way the query
# parameters are: an oversized value otherwise reaches asyncpg, raises DataError, and prints the
# statement and its parameters into the log.
DbId = Annotated[int, Path(ge=1, le=2_147_483_647)]


def get_camera_manager(request: Request) -> CameraManager:
    return request.app.state.camera_manager


def apply_site_scope(query, user: User, site_column=None):
    """Confine an account assigned to one site to that site's rows.

    The column is a parameter because the same rule is applied to cameras, to sites themselves
    and to anything else that carries a site. It used to hard-code ``Camera.site_id``, which is
    why the sites and alert-sound queries were written by hand beside it - and a rule written by
    hand is a rule that gets missed. Pass ``Site.id`` for a query over sites.
    """
    if user.site_id is None:
        return query
    column = site_column if site_column is not None else Camera.site_id
    return query.where(column == user.site_id)


def in_site_scope(user: User, site_id: int | None) -> bool:
    """Whether this account may touch a single row that belongs to this site.

    The object-level half of ``apply_site_scope``: routes that load a camera or a setting by id
    compare its site to the account's, and each of those comparisons used to be written out.
    A row with no site belongs to the installation rather than to a plant, so a site-confined
    account does not get it.
    """
    if user.site_id is None:
        return True
    return site_id is not None and site_id == user.site_id


async def require_scoped_site(
    site_id: int | None, db, user: User, detail: str = "Site not found"
) -> Site:
    """The site this account may read, or 404.

    An account confined to one site gets the same answer as a missing site, so a report - or a
    violation - cannot be used to discover that another plant exists. A portfolio owner may read
    the sites that carry its portfolio key and no others.

    This lived in the reports module, so the violation detail route did not have it and a
    portfolio owner could read any violation on any site by id. One rule, one function, both
    callers.
    """
    if site_id is None:
        raise HTTPException(status_code=404, detail=detail)
    site = await db.get(Site, site_id)
    if site is None or not in_site_scope(user, site.id):
        raise HTTPException(status_code=404, detail=detail)
    if requires_portfolio(user.role):
        portfolio = (user.portfolio or "").strip()
        if not portfolio or (site.portfolio or "").strip() != portfolio:
            raise HTTPException(status_code=404, detail=detail)
    return site


def zone_scope_condition(zone_column, zone: str):
    """The one rule for "inside this account's zone", as a SQL condition.

    It lives here because the rule was written in four places - the list, the queue, the
    dashboard counts and the evidence route - and every copy was a place the next change would
    miss. A row with no zone belongs to the whole site: it is a camera whose polygons were never
    drawn or a detection that fell outside all of them, not a row in somebody else's area.
    """
    return or_(zone_column == zone, zone_column.is_(None), func.trim(zone_column) == "")


def stranded_condition(now):
    """Rows that are past due, still open, and already at the top of the site chain.

    These are the site administrator's: the sweep cannot hand them to anybody above, so a row
    that reaches this role and is still late is late with the one person who can close it. The
    list is derived from the chain at query time - there is no "stuck" column to fall out of
    step with the rows, and no job has to remember to set it.
    """
    from app.core.violation_lifecycle import stranded_role_names

    return and_(
        Violation.resolved_at.is_(None),
        Violation.due_at.is_not(None),
        Violation.due_at < now,
        func.lower(func.trim(func.coalesce(Violation.responsible_role, ""))).in_(
            stranded_role_names()
        ),
    )


def apply_zone_scope(query, user: User, zone_column):
    """Confine an account whose role carries a zone to that zone's rows.

    ``requires_zone`` used to be checked only for non-emptiness: the account had to have a zone
    before it could act, and then acted on the whole site. The zone the permission table
    publishes is the zone the queries have to filter on.
    """
    if not requires_zone(user.role):
        return query
    zone = (user.zone or "").strip()
    if not zone:
        # Deny closed: the dependency refuses such an account before it gets here, and a query
        # that leaked the whole site because the zone was blank would be the same bug again.
        return query.where(false())
    # A violation with no zone is not "in somebody else's zone": it is a record from a camera
    # whose polygon was never drawn, or from a detection that landed outside every polygon.
    # Matching on the zone alone made those rows invisible to every zone-scoped account, and the
    # last rung of the site chain - the safety officer - is always zone-scoped, so an alert from
    # an unzoned camera was seen by nobody who had to act on it. They are visible to every
    # zone-scoped account at the same site, which the site scope on the same query confines.
    return query.where(zone_scope_condition(zone_column, zone))


def apply_portfolio_scope(query, user: User, site_column):
    """Confine a portfolio owner to the sites that carry its portfolio key."""
    if not requires_portfolio(user.role):
        return query
    portfolio = (user.portfolio or "").strip()
    if not portfolio:
        # Deny closed, exactly like a zone role with no zone.
        return query.where(false())
    return query.where(site_column.in_(select(Site.id).where(Site.portfolio == portfolio)))


def portfolio_visible(user: User, site_portfolio: str | None) -> bool:
    """Whether a site belongs to the portfolio this account answers for.

    The object-level twin of ``apply_portfolio_scope``. It used to answer True for every
    caller and was called nowhere, so a portfolio owner - whose account carries no site - read
    any camera, violation or report on the installation by id while the list routes showed
    only its own sites. A portfolio owner with no portfolio key sees nothing, exactly like the
    query filter.
    """
    if not requires_portfolio(user.role):
        return True
    own = (user.portfolio or "").strip()
    return bool(own) and (site_portfolio or "").strip() == own


def zone_visible(user: User, zone: str | None) -> bool:
    """Whether a single row is inside what this account may see.

    The twin of ``apply_zone_scope``, and it has to answer the same way: a row with no zone
    belongs to the site rather than to nobody, so a zone-scoped account may see it. When these
    two disagree the list shows a row the detail route answers 404 for, which is how the same
    violation became visible and invisible depending on the screen.
    """
    if not requires_zone(user.role):
        return True
    own = (user.zone or "").strip()
    if not own:
        return False
    row_zone = (zone or "").strip()
    return not row_zone or row_zone == own


def camera_visible(user: User, camera: Camera, site: Site | None = None) -> bool:
    """The object-level half of the camera list's scope: site first, then portfolio.

    ``site`` is the camera's site row. It is required for a portfolio owner, because the
    portfolio key lives on the site rather than on the camera; a camera with no site is not in
    anybody's portfolio.
    """
    if user.site_id is not None and camera.site_id != user.site_id:
        return False
    if requires_portfolio(user.role):
        return portfolio_visible(user, getattr(site, "portfolio", None))
    return True


def require_visible_camera(camera: Camera, user: User, site: Site | None = None) -> None:
    """Answer exactly like a missing row so out-of-scope cameras are not discoverable."""
    if not camera_visible(user, camera, site):
        raise HTTPException(status_code=404, detail="Camera not found")
