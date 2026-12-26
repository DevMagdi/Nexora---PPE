"""Who may do what, in one table.

The installation is organised the way a plant is: a platform operator, a site's own
administrator, the safety function (a manager who owns the rules and officers who work them),
supervisors on the floor, contractors who are the highest-risk people on site and the ones
nobody accounts for, auditors who must be able to check without changing anything, and
service accounts that are tokens rather than people.

Two rules shape this module:

* Scope before role. Every role carries the kind of scope it is meaningless without - a site,
  a site and a zone, a portfolio of sites, or the whole installation - and an account without
  that scope is refused rather than treated as global.
* One table. Roles, capabilities, scope kinds and levels live here and nowhere else. The API
  publishes this table and the console renders from it, so a role cannot exist in the UI that
  the server does not enforce.

Roles are named after the job, because the person deciding who gets an account thinks in jobs.
The capabilities underneath are what the routes check.
"""

from __future__ import annotations

# --- the roles ---------------------------------------------------------------------------

PLATFORM_ADMIN = "platform_admin"
SITE_ADMIN = "site_admin"
HSE_MANAGER = "hse_manager"
HSE_OFFICER = "hse_officer"
SITE_SUPERVISOR = "site_supervisor"
VIEWER = "viewer"
AUDITOR = "auditor"
PORTFOLIO_OWNER = "portfolio_owner"
CONTRACTOR_ADMIN = "contractor_admin"
CONTRACTOR_USER = "contractor_user"
SERVICE_ACCOUNT = "service_account"

ROLES: tuple[str, ...] = (
    PLATFORM_ADMIN,
    SITE_ADMIN,
    HSE_MANAGER,
    HSE_OFFICER,
    SITE_SUPERVISOR,
    VIEWER,
    AUDITOR,
    PORTFOLIO_OWNER,
    CONTRACTOR_ADMIN,
    CONTRACTOR_USER,
    SERVICE_ACCOUNT,
)

ROLE_LABELS: dict[str, str] = {
    PLATFORM_ADMIN: "مدير المنصة",
    SITE_ADMIN: "مدير الموقع",
    HSE_MANAGER: "مدير السلامة (HSE)",
    HSE_OFFICER: "مسؤول السلامة (HSE)",
    SITE_SUPERVISOR: "مشرف الموقع",
    VIEWER: "مشاهد (بث مباشر فقط)",
    AUDITOR: "مراجع / مفتش",
    PORTFOLIO_OWNER: "مالك محفظة المواقع",
    CONTRACTOR_ADMIN: "مدير المقاول",
    CONTRACTOR_USER: "مستخدم المقاول",
    SERVICE_ACCOUNT: "حساب خدمة",
}

# --- scope ------------------------------------------------------------------------------

SCOPE_GLOBAL = "global"  # the whole installation
SCOPE_PORTFOLIO = "portfolio"  # the sites under one portfolio owner
SCOPE_SITE = "site"  # exactly one site
SCOPE_SITE_ZONE = "site_zone"  # one site, and one zone inside it

ROLE_SCOPE: dict[str, str] = {
    PLATFORM_ADMIN: SCOPE_GLOBAL,
    SITE_ADMIN: SCOPE_SITE,
    HSE_MANAGER: SCOPE_SITE,
    HSE_OFFICER: SCOPE_SITE_ZONE,
    SITE_SUPERVISOR: SCOPE_SITE,
    VIEWER: SCOPE_SITE,
    AUDITOR: SCOPE_SITE,
    PORTFOLIO_OWNER: SCOPE_PORTFOLIO,
    CONTRACTOR_ADMIN: SCOPE_SITE_ZONE,
    CONTRACTOR_USER: SCOPE_SITE_ZONE,
    SERVICE_ACCOUNT: SCOPE_SITE,
}

# Seniority, used for one rule: an administrator may not create or promote an account at or
# above their own level, and may never touch an account above it.
ROLE_LEVELS: dict[str, int] = {
    PLATFORM_ADMIN: 100,
    PORTFOLIO_OWNER: 80,
    SITE_ADMIN: 70,
    HSE_MANAGER: 60,
    AUDITOR: 55,
    HSE_OFFICER: 50,
    SITE_SUPERVISOR: 40,
    CONTRACTOR_ADMIN: 30,
    VIEWER: 20,
    CONTRACTOR_USER: 10,
    SERVICE_ACCOUNT: 5,
}

# --- capabilities -----------------------------------------------------------------------

VIEW_VIOLATIONS = "view_violations"
RESOLVE_VIOLATIONS = "resolve_violations"
VIEW_REPORTS = "view_reports"
VIEW_ALERT_FAILURES = "view_alert_failures"
VIEW_LIVE = "view_live"
VIEW_RECORDING = "view_recording"
EXPORT_DATA = "export_data"
MANAGE_CAMERAS = "manage_cameras"
MANAGE_ZONES = "manage_zones"
MANAGE_USERS = "manage_users"
MANAGE_ALERT_SOUNDS = "manage_alert_sounds"
PROPOSE_DETECTION_RULE = "propose_detection_rule"
APPROVE_DETECTION_RULE = "approve_detection_rule"
MANAGE_RETENTION = "manage_retention"
MANAGE_SITE_SETTINGS = "manage_site_settings"
VIEW_AUDIT = "view_audit"
APPROVE_DUAL_CONTROL = "approve_dual_control"
GRANT_PROVIDER_ACCESS = "grant_provider_access"
MANAGE_SERVICE_TOKENS = "manage_service_tokens"
# Reading which checkpoint the installation runs and what it can raise. Operational
# information for the people who run the plant, not a secret and not a viewer's business.
VIEW_MODEL_IDENTITY = "view_model_identity"

CAPABILITIES: dict[str, frozenset[str]] = {
    # The platform operator runs the installation: accounts, sources, retention, provider
    # access. It answers for the platform, not for what a plant does day to day.
    PLATFORM_ADMIN: frozenset(
        {
            VIEW_VIOLATIONS,
            RESOLVE_VIOLATIONS,
            VIEW_REPORTS,
            VIEW_ALERT_FAILURES,
            VIEW_LIVE,
            VIEW_RECORDING,
            EXPORT_DATA,
            MANAGE_CAMERAS,
            MANAGE_ZONES,
            MANAGE_USERS,
            MANAGE_ALERT_SOUNDS,
            APPROVE_DETECTION_RULE,
            MANAGE_RETENTION,
            MANAGE_SITE_SETTINGS,
            VIEW_AUDIT,
            APPROVE_DUAL_CONTROL,
            GRANT_PROVIDER_ACCESS,
            MANAGE_SERVICE_TOKENS,
            VIEW_MODEL_IDENTITY,
        }
    ),
    # A site's own administrator: its people, its cameras, its zones, its approved rules. Not
    # retention, not provider access, not the platform.
    SITE_ADMIN: frozenset(
        {
            VIEW_VIOLATIONS,
            RESOLVE_VIOLATIONS,
            VIEW_REPORTS,
            VIEW_ALERT_FAILURES,
            VIEW_LIVE,
            VIEW_RECORDING,
            EXPORT_DATA,
            MANAGE_CAMERAS,
            MANAGE_ZONES,
            MANAGE_USERS,
            MANAGE_ALERT_SOUNDS,
            APPROVE_DETECTION_RULE,
            MANAGE_SITE_SETTINGS,
            APPROVE_DUAL_CONTROL,
            VIEW_AUDIT,
            VIEW_MODEL_IDENTITY,
        }
    ),
    # The safety manager owns the rules and the record, and proposes rather than applies:
    # a detection rule they write does nothing until a site administrator approves it.
    HSE_MANAGER: frozenset(
        {
            VIEW_VIOLATIONS,
            RESOLVE_VIOLATIONS,
            VIEW_REPORTS,
            VIEW_ALERT_FAILURES,
            VIEW_LIVE,
            VIEW_RECORDING,
            EXPORT_DATA,
            PROPOSE_DETECTION_RULE,
            MANAGE_ZONES,
            VIEW_AUDIT,
            VIEW_MODEL_IDENTITY,
        }
    ),
    # The safety officer works the alerts in their own zone, including the ones that failed:
    # an officer who cannot see that a channel is broken keeps working a shift nobody hears
    # about.
    HSE_OFFICER: frozenset(
        {
            VIEW_VIOLATIONS,
            RESOLVE_VIOLATIONS,
            VIEW_REPORTS,
            VIEW_ALERT_FAILURES,
            VIEW_LIVE,
            VIEW_RECORDING,
        }
    ),
    # The supervisor acts on the floor, in their own site.
    SITE_SUPERVISOR: frozenset(
        {
            VIEW_VIOLATIONS,
            RESOLVE_VIOLATIONS,
            VIEW_REPORTS,
            VIEW_ALERT_FAILURES,
            VIEW_LIVE,
            MANAGE_CAMERAS,
            MANAGE_ZONES,
            MANAGE_ALERT_SOUNDS,
            VIEW_MODEL_IDENTITY,
        }
    ),
    # Live only. No playback, no export - and the console's live screen is opened per site by
    # that site's administrator.
    VIEWER: frozenset({VIEW_LIVE}),
    # Reads the record and the trail, watches within a period they name, changes nothing.
    AUDITOR: frozenset(
        {VIEW_VIOLATIONS, VIEW_REPORTS, VIEW_ALERT_FAILURES, VIEW_RECORDING, VIEW_AUDIT}
    ),
    # Owns several sites and answers for them; no technical control anywhere.
    PORTFOLIO_OWNER: frozenset({VIEW_VIOLATIONS, VIEW_REPORTS, VIEW_ALERT_FAILURES, VIEW_LIVE}),
    # Contractors are the highest-risk accounts on site: a zone, an end date, and the least
    # they can do their job with.
    CONTRACTOR_ADMIN: frozenset({VIEW_VIOLATIONS, VIEW_LIVE, MANAGE_USERS}),
    CONTRACTOR_USER: frozenset({VIEW_VIOLATIONS}),
    # A token, not a person: it can do exactly what it was issued for and nothing else.
    SERVICE_ACCOUNT: frozenset({VIEW_VIOLATIONS}),
}

# Accounts that can arm a zone, name the vest colour that opens it, add a camera, change an
# account or approve a rule: a stolen password alone must not be enough for these.
TWO_FACTOR_ROLES: frozenset[str] = frozenset(
    {
        PLATFORM_ADMIN,
        SITE_ADMIN,
        HSE_MANAGER,
        SITE_SUPERVISOR,
        PORTFOLIO_OWNER,
        CONTRACTOR_ADMIN,
        SERVICE_ACCOUNT,
    }
)

# Roles whose accounts must carry an end date: a contractor who left the site must lose access
# without anybody remembering to switch the account off.
EXPIRING_ROLES: frozenset[str] = frozenset({CONTRACTOR_ADMIN, CONTRACTOR_USER})

# The three actions that need two different people to agree.
DUAL_CONTROL_ACTIONS: dict[str, str] = {
    "detection_rule.change": "تعديل قاعدة كشف",
    "retention.delete_or_shorten": "حذف أو تقصير مدة الاحتفاظ",
    "export.bulk": "تصدير جماعي",
}

# Names the product used before the model was widened. An installation upgrading in place
# keeps working: the old value is read as its new role, and the migration rewrites it.
LEGACY_ROLE_ALIASES: dict[str, str] = {
    "admin": PLATFORM_ADMIN,
    "supervisor": SITE_SUPERVISOR,
    "hse": HSE_OFFICER,
    # A plant manager answered for the record and changed no equipment. The closest role that
    # still reads that way is the portfolio owner: the record and the reports, no controls.
    "site_manager": PORTFOLIO_OWNER,
    "contractor": CONTRACTOR_USER,
    "viewer": VIEWER,
}

# The names the code and existing installations still carry. They resolve through the alias
# table above; nothing new should be written with them.
ADMIN = "admin"
SUPERVISOR = "supervisor"
HSE = "hse"
SITE_MANAGER = "site_manager"
CONTRACTOR = "contractor"


def normalise_role(role: str | None) -> str:
    """The role this value means today, or the empty string for an unknown one."""
    if not role:
        return ""
    value = str(role).strip()
    value = LEGACY_ROLE_ALIASES.get(value, value)
    return value if value in CAPABILITIES else ""


def can(role: str, capability: str) -> bool:
    resolved = normalise_role(role)
    return bool(resolved) and capability in CAPABILITIES[resolved]


def capabilities(role: str) -> list[str]:
    resolved = normalise_role(role)
    return sorted(CAPABILITIES.get(resolved, frozenset()))


def requires_2fa(role: str) -> bool:
    return normalise_role(role) in TWO_FACTOR_ROLES


def requires_site(role: str) -> bool:
    """True when the role cannot mean anything without a site (or a site and a zone)."""
    return ROLE_SCOPE.get(normalise_role(role), SCOPE_GLOBAL) in {SCOPE_SITE, SCOPE_SITE_ZONE}


def requires_portfolio(role: str) -> bool:
    """True when the role means a portfolio of sites rather than the whole installation."""
    return ROLE_SCOPE.get(normalise_role(role)) == SCOPE_PORTFOLIO


def requires_zone(role: str) -> bool:
    return ROLE_SCOPE.get(normalise_role(role)) == SCOPE_SITE_ZONE


def requires_expiry(role: str) -> bool:
    return normalise_role(role) in EXPIRING_ROLES


def level(role: str) -> int:
    return ROLE_LEVELS.get(normalise_role(role), 0)


# A role that administers accounts, and the roles it may hand out. A contractor administrator
# administers contractors: the client's own staff, and the roles above them, are not its to
# create, even where the level ordering would allow it.
ASSIGNABLE_ROLES: dict[str, frozenset[str]] = {
    CONTRACTOR_ADMIN: frozenset({CONTRACTOR_USER}),
}

# Roles no screen may hand out, whatever the actor's seniority. A platform administrator is
# provisioned by the CLI; a service account cannot sign in at all (the login route refuses it by
# design), so an account issued from a screen with that role is a login nobody can use. Both come
# from `python -m app.cli create --role ...`. Adding one here removes it from every screen at
# once, and the API refuses it too, because `may_assign` reads the same set.
CLI_ONLY_ROLES: frozenset[str] = frozenset({PLATFORM_ADMIN, SERVICE_ACCOUNT})


def may_hand_out(actor_role: str | None, target_role: str) -> bool:
    """What a screen may offer: never a CLI-only role, otherwise whatever the actor may assign.

    One function, so the catalogue and the route cannot disagree about a role the console
    offers and the API refuses - the disagreement that put a service account in a create form.
    """
    target = normalise_role(target_role)
    if not target or target in CLI_ONLY_ROLES:
        return False
    return actor_role is None or may_assign(actor_role, target)


def may_assign(actor_role: str, target_role: str) -> bool:
    """Whether this account may create, or promote another account to, target_role."""
    actor = normalise_role(actor_role)
    target = normalise_role(target_role)
    if not actor or not target or target in CLI_ONLY_ROLES:
        return False
    allowed = ASSIGNABLE_ROLES.get(actor)
    if allowed is not None and target not in allowed:
        return False
    return outranks(actor, target)


def outranks(actor_role: str, target_role: str) -> bool:
    """Whether the actor may create, promote or edit an account holding target_role."""
    return level(actor_role) > level(target_role)


def permission_table() -> dict:
    """The whole model, for the API and the console. One source, rendered, not duplicated."""
    return {
        "roles": [
            {
                "role": role,
                "label": ROLE_LABELS[role],
                "scope": ROLE_SCOPE[role],
                "level": ROLE_LEVELS[role],
                "capabilities": sorted(CAPABILITIES[role]),
                "two_factor": role in TWO_FACTOR_ROLES,
                "requires_expiry": role in EXPIRING_ROLES,
            }
            for role in ROLES
        ],
        "capabilities": sorted(
            {capability for values in CAPABILITIES.values() for capability in values}
        ),
        "scopes": [SCOPE_GLOBAL, SCOPE_PORTFOLIO, SCOPE_SITE, SCOPE_SITE_ZONE],
        "dual_control_actions": DUAL_CONTROL_ACTIONS,
        "legacy_aliases": LEGACY_ROLE_ALIASES,
    }
