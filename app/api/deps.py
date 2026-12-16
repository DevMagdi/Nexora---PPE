from __future__ import annotations

from fastapi import HTTPException, Request

from app.camera.manager import CameraManager
from app.db.models import Camera, User


def get_camera_manager(request: Request) -> CameraManager:
    return request.app.state.camera_manager


def apply_site_scope(query, user: User):
    """Confine an account assigned to one site to that site's rows."""
    if user.site_id is None:
        return query
    return query.where(Camera.site_id == user.site_id)


def camera_visible(user: User, camera: Camera) -> bool:
    return user.site_id is None or camera.site_id == user.site_id


def require_visible_camera(camera: Camera, user: User) -> None:
    """Answer exactly like a missing row so out-of-scope cameras are not discoverable."""
    if not camera_visible(user, camera):
        raise HTTPException(status_code=404, detail="Camera not found")
