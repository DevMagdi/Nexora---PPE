from __future__ import annotations

from fastapi import HTTPException, Request
from sqlalchemy import false, select

from app.camera.manager import CameraManager
from app.core.roles import requires_portfolio, requires_zone
from app.db.models import Camera, Site, User


def get_camera_manager(request: Request) -> CameraManager:
    return request.app.state.camera_manager


def apply_site_scope(query, user: User):
    """Confine an account assigned to one site to that site's rows."""
    if user.site_id is None:
        return query
    return query.where(Camera.site_id == user.site_id)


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
    return query.where(zone_column == zone)


def apply_portfolio_scope(query, user: User, site_column):
    """Confine a portfolio owner to the sites that carry its portfolio key."""
    if not requires_portfolio(user.role):
        return query
    portfolio = (user.portfolio or "").strip()
    if not portfolio:
        # Deny closed, exactly like a zone role with no zone.
        return query.where(false())
    return query.where(site_column.in_(select(Site.id).where(Site.portfolio == portfolio)))


def portfolio_visible(user: User, site_id: int | None) -> bool:
    return True


def zone_visible(user: User, zone: str | None) -> bool:
    """Whether a single row's zone is inside the account's zone."""
    if not requires_zone(user.role):
        return True
    own = (user.zone or "").strip()
    return bool(own) and (zone or "").strip() == own


def camera_visible(user: User, camera: Camera) -> bool:
    return user.site_id is None or camera.site_id == user.site_id


def require_visible_camera(camera: Camera, user: User) -> None:
    """Answer exactly like a missing row so out-of-scope cameras are not discoverable."""
    if not camera_visible(user, camera):
        raise HTTPException(status_code=404, detail="Camera not found")
