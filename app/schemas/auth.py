from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.password_policy import validate_password

UserRole = Literal["admin", "supervisor", "hse", "site_manager", "contractor", "viewer"]


class LoginResponse(BaseModel):
    authenticated: bool = True
    must_change_password: bool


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
    # Provisioning an administrator is the CLI's job, so no screen offers it.
    assignable: bool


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
    role: Literal["supervisor", "hse", "site_manager", "contractor", "viewer"] = "viewer"
    # NULL means every site; a value confines the account to that site.
    site_id: int | None = Field(default=None, gt=0)


class UserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["supervisor", "hse", "site_manager", "contractor", "viewer"] | None = None
    is_active: bool | None = None
    site_id: int | None = Field(default=None, gt=0)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    role: UserRole
    site_id: int | None = None
    is_active: bool
    must_change_password: bool
    created_at: datetime


class UserIssuedResponse(UserResponse):
    initial_password: str


class AuditLogResponse(BaseModel):
    id: int
    actor_user_id: int | None
    action: str
    target_type: str | None
    target_id: str | None
    ip_hash: str | None
    details: dict
    created_at: datetime
