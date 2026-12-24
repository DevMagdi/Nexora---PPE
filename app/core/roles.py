"""Who may do what, in one table.

The product has to fit how an Egyptian site is actually organised: an HSE officer who owns
safety, a site supervisor who acts on alerts, a plant manager who answers for the site, and
contractors, who are the highest-risk group on site and the ones nobody accounts for.

Roles are named after the job, not after a permission level, because the person deciding who
gets which account thinks in jobs. The capabilities underneath are what the routes check.
"""

from __future__ import annotations

ADMIN = "admin"
SUPERVISOR = "supervisor"
HSE = "hse"
SITE_MANAGER = "site_manager"
CONTRACTOR = "contractor"
VIEWER = "viewer"

ROLES: tuple[str, ...] = (ADMIN, SUPERVISOR, HSE, SITE_MANAGER, CONTRACTOR, VIEWER)

ROLE_LABELS: dict[str, str] = {
    ADMIN: "مدير النظام",
    SUPERVISOR: "مشرف الموقع",
    HSE: "مسؤول السلامة (HSE)",
    SITE_MANAGER: "مدير المصنع",
    CONTRACTOR: "مقاول",
    VIEWER: "مشاهد",
}

# What each capability means, so a route can ask a question about the job rather than about a
# role name, and adding a role later does not mean editing every route.
VIEW_VIOLATIONS = "view_violations"
RESOLVE_VIOLATIONS = "resolve_violations"
VIEW_REPORTS = "view_reports"
VIEW_ALERT_FAILURES = "view_alert_failures"
MANAGE_CAMERAS = "manage_cameras"
MANAGE_ZONES = "manage_zones"
MANAGE_USERS = "manage_users"
MANAGE_ALERT_SOUNDS = "manage_alert_sounds"

CAPABILITIES: dict[str, frozenset[str]] = {
    # The administrator runs the installation: accounts, sources, everything.
    ADMIN: frozenset(
        {
            VIEW_VIOLATIONS,
            RESOLVE_VIOLATIONS,
            VIEW_REPORTS,
            VIEW_ALERT_FAILURES,
            MANAGE_CAMERAS,
            MANAGE_ZONES,
            MANAGE_USERS,
            MANAGE_ALERT_SOUNDS,
        }
    ),
    # The supervisor acts on the floor: sees alerts, closes them, tunes zones and sounds.
    SUPERVISOR: frozenset(
        {
            VIEW_VIOLATIONS,
            RESOLVE_VIOLATIONS,
            VIEW_REPORTS,
            VIEW_ALERT_FAILURES,
            MANAGE_CAMERAS,
            MANAGE_ZONES,
            MANAGE_ALERT_SOUNDS,
        }
    ),
    # The HSE officer owns the record: reads everything about safety, changes no equipment.
    HSE: frozenset({VIEW_VIOLATIONS, RESOLVE_VIOLATIONS, VIEW_REPORTS, VIEW_ALERT_FAILURES}),
    # The plant manager answers for the site: the record and the reports, nothing operational.
    SITE_MANAGER: frozenset({VIEW_VIOLATIONS, VIEW_REPORTS, VIEW_ALERT_FAILURES}),
    # A contractor sees what happened in the area they are working in and nothing else. The
    # site is enforced on the account (site_id), and the account cannot change anything.
    CONTRACTOR: frozenset({VIEW_VIOLATIONS}),
    VIEWER: frozenset({VIEW_VIOLATIONS}),
}

# The accounts that can arm a zone, name the vest colour that opens it, add a camera or
# change an account: a stolen password alone must not be enough for these.
TWO_FACTOR_ROLES: frozenset[str] = frozenset({ADMIN, SUPERVISOR})


# A contractor account with no site would see every plant that ever signed up, which is the
# opposite of the point. Confinement is a requirement of the role, not a preference.
SITE_CONFINED_ROLES: frozenset[str] = frozenset({CONTRACTOR})


def can(role: str, capability: str) -> bool:
    return capability in CAPABILITIES.get(role, frozenset())


def capabilities(role: str) -> list[str]:
    return sorted(CAPABILITIES.get(role, frozenset()))


def requires_2fa(role: str) -> bool:
    return role in TWO_FACTOR_ROLES


def requires_site(role: str) -> bool:
    return role in SITE_CONFINED_ROLES


__all__ = [
    "ADMIN",
    "CAPABILITIES",
    "CONTRACTOR",
    "HSE",
    "ROLES",
    "ROLE_LABELS",
    "SITE_CONFINED_ROLES",
    "SITE_MANAGER",
    "SUPERVISOR",
    "TWO_FACTOR_ROLES",
    "requires_2fa",
    "VIEWER",
    "can",
    "capabilities",
    "requires_site",
]
