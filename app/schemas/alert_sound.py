from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AlertSoundScope = Literal["default", "site", "camera"]


class AlertSoundUpsert(BaseModel):
    """Write one choice at one scope. The scope decides which target is required."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    scope: AlertSoundScope
    site_id: int | None = Field(default=None, gt=0)
    camera_id: int | None = Field(default=None, gt=0)
    alert_type: str = Field(min_length=1, max_length=50)
    sound: str = Field(min_length=1, max_length=30)
    enabled: bool = True

    @model_validator(mode="after")
    def _target_matches_scope(self) -> AlertSoundUpsert:
        if self.scope == "default" and (self.site_id is not None or self.camera_id is not None):
            raise ValueError("A tenant default carries no site or camera")
        if self.scope == "site" and (self.site_id is None or self.camera_id is not None):
            raise ValueError("A site override needs site_id and no camera_id")
        if self.scope == "camera" and (self.camera_id is None or self.site_id is not None):
            raise ValueError("A camera override needs camera_id and no site_id")
        return self


class EffectiveSound(BaseModel):
    sound: str
    enabled: bool
    source: Literal["camera", "site", "default", "builtin"]


class AlertSoundEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scope: AlertSoundScope
    site_id: int | None
    camera_id: int | None
    alert_type: str
    sound: str
    enabled: bool
    updated_at: datetime


class AlertSoundOption(BaseModel):
    key: str
    label_ar: str
    label_en: str
    description_ar: str
    url: str


class AlertTypeOption(BaseModel):
    key: str
    label_ar: str
    label_en: str
    default_sound: str
    # False when the loaded checkpoint exports no such class, so the alert can
    # never fire. None when the capabilities are unknown (no detector yet).
    supported: bool | None = None


class AlertSoundSettings(BaseModel):
    sounds: list[AlertSoundOption]
    alert_types: list[AlertTypeOption]
    overrides: list[AlertSoundEntry]
    defaults: dict[str, EffectiveSound]
    sites: dict[int, dict[str, EffectiveSound]]
    cameras: dict[int, dict[str, EffectiveSound]]
