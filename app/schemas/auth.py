from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.password_policy import validate_password

# The eleven roles, spelled out because this module is imported where roles.py is not, and
# because a response that carries a name the catalogue does not know is a bug worth failing on.
# The drift test compares this Literal with app/core/roles.py, so a new role fails here until
# both are updated - which is the point.
UserRole = Literal[
    "platform_admin",
    "site_admin",
    "hse_manager",
    "hse_officer",
    "site_supervisor",
    "viewer",
    "auditor",
    "portfolio_owner",
    "contractor_admin",
    "contractor_user",
    "service_account",
]


class LoginResponse(BaseModel):
    authenticated: bool = True
    must_change_password: bool
    # Set when this account must present a second factor and has not enrolled one yet: the
    # response carries the seed once, and nothing else works until a code is confirmed.
    totp_setup_required: bool = False
    totp_secret: str | None = None
    totp_provisioning_uri: str | None = None


class TotpEnrolRequest(BaseModel):
    code: str = Field(min_length=6, max_length=10)


class SessionResponse(BaseModel):
    id: str
    created_at: datetime
    last_seen_at: datetime
    user_agent: str | None = None
    current: bool = False


class MeResponse(BaseModel):
    id: int
    username: str
    role: UserRole
    must_change_password: bool
    # What this account may do, from the one capability table. The screens read this instead
    # of comparing role names, so adding a role never means editing every screen.
    capabilities: list[str] = []
    site_id: int | None = None


class RoleOption(BaseModel):
    key: str
    label_ar: str
    # Provisioning a platform administrator is the CLI's job, so no screen offers it.
    assignable: bool
    # Seniority, from the one table: a screen compares levels instead of naming roles.
    level: int
    # The server's own rule about the role: an account with it is meaningless without a
    # portfolio, so the create form asks for one exactly when the role needs it.
    requires_portfolio: bool = False


class RolesResponse(BaseModel):
    roles: list[RoleOption]


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        validate_password(value)
        return value


class UserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    # Provisioning additional administrators is reserved for the local CLI.
    role: Literal[
        "platform_admin",
        "site_admin",
        "hse_manager",
        "hse_officer",
        "site_supervisor",
        "viewer",
        "auditor",
        "portfolio_owner",
        "contractor_admin",
        "contractor_user",
        "service_account",
    ] = "viewer"
    # NULL means every site; a value confines the account to that site.
    site_id: int | None = Field(default=None, gt=0)
    # The zone an officer or a contractor works in: the second half of their scope.
    zone: str | None = Field(default=None, max_length=80)
    # The portfolio a portfolio owner answers for: the sites that carry the same key.
    portfolio: str | None = Field(default=None, max_length=80)
    # Contractor accounts end: the login refuses once this date has passed.
    access_expires_at: datetime | None = None


class UserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: (
        Literal[
            "platform_admin",
            "site_admin",
            "hse_manager",
            "hse_officer",
            "site_supervisor",
            "viewer",
            "auditor",
            "portfolio_owner",
            "contractor_admin",
            "contractor_user",
            "service_account",
        ]
        | None
    ) = None
    is_active: bool | None = None
    site_id: int | None = Field(default=None, gt=0)
    zone: str | None = Field(default=None, max_length=80)
    portfolio: str | None = Field(default=None, max_length=80)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    role: UserRole
    # The role's name in the language the screen shows. Without it a console announcing a
    # change has a code to translate, and a second translation table is how the screen and the
    # server start disagreeing about what a role is called.
    role_label_ar: str = ""
    # The role's seniority from the one table, so a screen can compare accounts without
    # knowing any role by name.
    level: int = 0
    zone: str | None = None
    portfolio: str | None = None
    access_expires_at: datetime | None = None
    site_id: int | None = None
    is_active: bool
    must_change_password: bool
    created_at: datetime


class UserIssuedResponse(UserResponse):
    initial_password: str


class ServiceTokenIssueRequest(BaseModel):
    """Mint a token for an existing service account.

    The account is the principal; the token carries the subset of capabilities it was issued
    for. Naming capabilities rather than a role is deliberate: a token is a machine identity,
    and "everything an HSE officer can do" is more than most integrations need.
    """

    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=100)
    label: str = Field(min_length=1, max_length=120)
    capabilities: list[str] = Field(min_length=1)
    expires_at: datetime | None = None


class ServiceTokenIssuedResponse(BaseModel):
    id: int
    username: str
    label: str
    capabilities: list[str]
    expires_at: datetime | None
    # Shown once, at issue time. Only its hash is stored.
    token: str


class AuditLogResponse(BaseModel):
    id: int
    actor_user_id: int | None
    action: str
    target_type: str | None
    target_id: str | None
    ip_hash: str | None
    details: dict
    created_at: datetime


class AuditCheckpointResponse(BaseModel):
    """The anchor outside the trail: how many sealed rows existed, and when it was written."""

    id: int
    row_count: int
    at: datetime


class AuditChainVerdictResponse(BaseModel):
    """The verifier's answer, with what it covered and when it was computed.

    ``complete`` is the field that keeps the answer honest: a check that read only the newest
    rows can say those rows are intact and that nothing has been deleted since the anchor, and
    it cannot say anything about the rows before them. ``checked_rows`` of ``total_rows`` and
    ``computed_at`` are what let a reader judge how much the verdict is worth right now.
    """

    ok: bool
    # What the verifier established, as a value the console can translate. ``reason`` stays the
    # verifier's own English sentence, shown as the technical detail rather than as the verdict.
    code: str
    first_bad_id: int | None
    reason: str
    unsealed: int
    # How many sealed rows were actually hashed. Zero means nothing was verified, whatever
    # ``checked_rows`` says about rows that were merely read.
    sealed_checked: int
    checkpoint: AuditCheckpointResponse | None
    # True when the anchor verified at its own position - not when the tail is covered. Rows
    # written after the checkpoint are not anchored until the next run, and
    # ``rows_since_anchor`` is how many sealed rows that is.
    tail_anchored: bool
    rows_since_anchor: int
    checked_rows: int
    total_rows: int
    complete: bool
    computed_at: datetime
    cached: bool
