from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.camera.dvr import VENDORS
from app.camera.types import SOURCE_TYPES
from app.core.auth import get_current_user, require_capability, require_roles
from app.core.config import settings
from app.core.model_status import capability_report, identity
from app.core.postprocess import NEAR_TIE_MARGIN, NEGATIVE_CLEAR_MARGIN
from app.core.roles import permission_table
from app.db.models import User

router = APIRouter(prefix="/meta", tags=["industrial configuration"])


@router.get("/ppe-classes")
def ppe_classes(request: Request, user: User = Depends(get_current_user)):
    return capability_report(getattr(request.app.state, "detector", None))


@router.get("/system")
def system_meta(
    request: Request, user: User = Depends(require_capability("view_model_identity"))
):
    """The installation's own shape - checkpoint, confidence, capability matrix.

    Gated on one capability rather than a list of role names: it names the model the site
    runs and what it can and cannot raise, which is operational information for the people
    who run the plant - the site administrator, the safety manager, the supervisor - and not
    something every viewer needs. A role that runs an installation holds the capability; no
    route and no screen keeps a second list of who may look."""
    detector = getattr(request.app.state, "detector", None)
    classes = capability_report(detector)
    model = identity(detector)
    return {
        "platform_name": "MANTIQ PPE",
        "scope": "industrial",
        # The checkpoint that is actually loaded, not the historical default: an operator
        # who swapped the weights reads it here to confirm the swap, with the hash, the
        # size, the backend and the class map beside it.
        "model": model["filename"],
        "model_identity": model,
        "confidence": settings.DETECTION_CONFIDENCE,
        "negative_confidence": settings.DETECTION_NEGATIVE_CONFIDENCE,
        "effective_negative_confidence": max(
            settings.DETECTION_CONFIDENCE, settings.DETECTION_NEGATIVE_CONFIDENCE
        ),
        "capabilities_known": classes["capabilities_known"],
        "supported_negative_rules": classes["supported_negative_rules"],
        "checkpoint_classes": classes["checkpoint_classes"],
        # Computed from the loaded weights, never written by hand: which rules these
        # weights can raise, which they can only display, and which classes the checkpoint
        # does not emit at all. A zero on a dashboard is not evidence that a rule works.
        "rules_that_cannot_alert": classes["rules_that_cannot_alert"],
        "rules_that_cannot_display": classes["rules_that_cannot_display"],
        "missing_product_classes": classes["missing_product_classes"],
        "dropped_checkpoint_classes": classes["dropped_checkpoint_classes"],
        "undeclared_checkpoint_classes": classes["undeclared_checkpoint_classes"],
        "conflict_policy": {
            "near_tie_margin": NEAR_TIE_MARGIN,
            "negative_clear_margin": NEGATIVE_CLEAR_MARGIN,
        },
        "max_upload_mb": settings.MAX_UPLOAD_MB,
        "max_video_seconds": settings.MAX_UPLOAD_VIDEO_SECONDS,
        "rules": classes["items"],
        "supported_source_types": list(SOURCE_TYPES),
        "recommended_source_type": "dvr",
        # The DVR families a plant is likely to already own, with the channel path each
        # one uses. The form builds the URL from these; nobody has to type a path.
        "dvr_vendors": [
            {
                "key": vendor.key,
                "label": vendor.label,
                "note": vendor.note,
                "covers": vendor.covers,
            }
            for vendor in VENDORS.values()
        ],
        "stream_profiles": ["main", "sub"],
        "rtsp_sources_enabled": bool(settings.rtsp_prefixes),
        "http_sources_enabled": bool(settings.http_camera_prefixes),
        "file_sources_enabled": bool(settings.ALLOWED_VIDEO_DIR),
        "usb_sources_enabled": settings.APP_ENV == "dev" and settings.ENABLE_USB_SOURCES,
        "usb_device_indices": sorted(settings.usb_device_indices)
        if settings.APP_ENV == "dev" and settings.ENABLE_USB_SOURCES
        else [],
        "onvif_mode": "metadata_only",
    }


@router.get("/process")
def process_footprint(request: Request, user: User = Depends(require_roles("admin"))):
    """What this process is costing, in megabytes.

    A free instance has 512 MB and the platform kills the process when it goes over, which
    looks to everyone else like the service "just going down". This answers the question the
    kill raises - how much is the process using, and is the model loaded - without shell
    access, on any deployment, including a customer's on-prem box.
    """
    import os
    import resource
    import threading

    rss_mb = None
    try:
        with open("/proc/self/status", encoding="ascii") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    rss_mb = round(int(line.split()[1]) / 1024, 1)
                    break
    except OSError:
        rss_mb = None
    peak_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    detector = getattr(request.app.state, "detector", None)
    return {
        "pid": os.getpid(),
        "rss_mb": rss_mb,
        "peak_rss_mb": peak_mb,
        "threads": threading.active_count(),
        "detector_loaded": bool(getattr(detector, "loaded", detector is not None)),
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": settings.DB_MAX_OVERFLOW,
    }


@router.get("/permissions")
async def permissions(user: User = Depends(get_current_user)):
    """The permission table the console renders from.

    One source: the roles, their labels, the scope each one needs, their level, and the
    capabilities each one holds. The console builds its screens from this, so a role cannot
    appear in the interface that the server does not enforce.
    """
    return permission_table()
