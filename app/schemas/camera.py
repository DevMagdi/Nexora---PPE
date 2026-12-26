from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from app.camera.types import NETWORK_TYPES, SourceType
from app.core.ppe import sanitize_enabled_classes
from app.core.vest_colour import VEST_COLOURS

DvrVendor = Literal["hikvision", "dahua", "uniview"]
DvrStream = Literal["main", "sub"]

ConnectionStatus = Literal["starting", "running", "retrying", "stopped", "completed", "error"]


class CameraCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    source_type: SourceType = Field(validation_alias=AliasChoices("source_type", "type"))
    source_uri: str | None = Field(default=None, min_length=1, max_length=500)
    device_index: int | None = Field(default=None, ge=0, le=15, strict=True)
    port: int | None = Field(default=None, ge=1, le=65535)
    source_username: str | None = Field(
        default=None, max_length=128, json_schema_extra={"writeOnly": True}
    )
    source_password: SecretStr | None = Field(default=None, max_length=128)
    clear_credentials: bool = False
    auth_mode: Literal["basic", "digest"] = "basic"
    onvif_device_uri: str | None = Field(default=None, max_length=500)
    # A DVR channel: the vendor path is built from these, so the same person stays
    # 350 px on the main stream instead of 131 px on the substream.
    dvr_vendor: DvrVendor | None = None
    dvr_channel: int | None = Field(default=None, ge=1, le=64, strict=True)
    dvr_stream: DvrStream | None = None
    site_id: int | None = Field(default=None, gt=0)
    enabled_classes: list[str] | None = None

    @field_validator("enabled_classes")
    @classmethod
    def validate_enabled(cls, value):
        return sanitize_enabled_classes(value)

    @model_validator(mode="after")
    def validate_source_fields(self):
        if self.source_type == "usb":
            if self.device_index is None or self.source_uri is not None:
                raise ValueError("USB requires device_index and does not accept source_uri")
        elif self.source_uri is None or self.device_index is not None:
            raise ValueError(
                "This source type requires source_uri and does not accept device_index"
            )
        if self.source_type == "dvr":
            if self.dvr_vendor is None or self.dvr_channel is None:
                raise ValueError("DVR sources require dvr_vendor and dvr_channel")
        elif self.dvr_vendor or self.dvr_channel or self.dvr_stream:
            raise ValueError("DVR fields are only valid for DVR channel sources")
        if self.source_type not in NETWORK_TYPES and (
            self.port is not None
            or self.source_username is not None
            or self.source_password is not None
            or self.clear_credentials
            or self.auth_mode != "basic"
            or self.onvif_device_uri
        ):
            raise ValueError("Network/authentication fields are not valid for file/USB sources")
        return self


class CameraUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(None, min_length=1, max_length=100)
    source_type: SourceType | None = Field(
        default=None, validation_alias=AliasChoices("source_type", "type")
    )
    source_uri: str | None = Field(None, min_length=1, max_length=500)
    device_index: int | None = Field(default=None, ge=0, le=15, strict=True)
    port: int | None = Field(default=None, ge=1, le=65535)
    source_username: str | None = Field(
        default=None, max_length=128, json_schema_extra={"writeOnly": True}
    )
    source_password: SecretStr | None = Field(default=None, max_length=128)
    clear_credentials: bool = False
    auth_mode: Literal["basic", "digest"] | None = None
    onvif_device_uri: str | None = Field(default=None, max_length=500)
    # A DVR channel: the vendor path is built from these, so the same person stays
    # 350 px on the main stream instead of 131 px on the substream.
    dvr_vendor: DvrVendor | None = None
    dvr_channel: int | None = Field(default=None, ge=1, le=64, strict=True)
    dvr_stream: DvrStream | None = None
    site_id: int | None = Field(default=None, gt=0)
    enabled_classes: list[str] | None = None

    @field_validator("enabled_classes")
    @classmethod
    def validate_enabled(cls, value):
        return sanitize_enabled_classes(value)


class CameraResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    source_type: SourceType
    source_uri: str
    device_index: int | None = None
    port: int | None = None
    auth_mode: Literal["basic", "digest"] = "basic"
    onvif_device_uri: str | None = None
    dvr_vendor: str | None = None
    dvr_channel: int | None = None
    dvr_stream: str | None = None
    site_id: int | None
    enabled_classes: list[str]
    # "silent" means the camera alerts nowhere until a work zone is drawn; "whole_frame"
    # is the grandfathered behaviour and the UI must mark those cameras as unzoned.
    zone_mode: Literal["silent", "whole_frame"] = "whole_frame"
    # What this camera does with a PPE box that has no person box to anchor it to a zone.
    # "anchored" is the historical behaviour and the default, so nothing changes silently.
    zone_gate_mode: Literal["anchored", "unanchored", "off"] = "anchored"
    # The camera's own health, stated rather than implied by a calm screen: blind,
    # moved, wrong clock or too small a picture.
    health: dict | None = None
    # A file is evidence and every frame of it is analysed, so these say how far it has got:
    # "N of N" when it finished, "k of N" while it runs. None for a live camera, which has no end.
    frames_analysed: int | None = None
    frames_total: int | None = None
    # True while a detected view change means the drawn zones need a person to confirm
    # them before violations count again.
    # True when no work zone is drawn on this camera: its detections land outside every polygon,
    # so the violations it raises carry no zone. They are visible at the site now, but the camera
    # is still misconfigured and the site administrator has to see it as that rather than as a
    # camera that quietly finds nothing. None means the caller did not load the zones.
    zone_missing: bool | None = None
    # A camera whose only zones are ignore or restricted has no work zone, so its alerts are
    # discarded exactly like a camera with no zone at all - but ``zone_missing`` is false and
    # the console could not tell. None means the caller did not load the zones.
    work_zone_missing: bool | None = None
    zones_stale: bool = False
    # PPE detections this camera's work-zone gate discarded in the last hour and the last
    # day. A camera that sees a worker and drops every alert because the drawn zone does
    # not cover him reads as calm; this is how the operator finds out it was the zone.
    zone_gate_dropped_last_hour: int = 0
    zone_gate_dropped_last_day: int = 0
    # Enabled rules these weights can never raise, because the loaded checkpoint emits no
    # class for them. Accepted, never refused: a site may keep a rule set for the checkpoint
    # it installs later. Silence is what is not allowed - a rule that can never fire reads
    # on screen exactly like a rule that fires and finds nothing.
    rules_the_checkpoint_cannot_raise: list[str] = []
    is_active: bool
    created_at: datetime
    is_running: bool = False
    connection_status: ConnectionStatus = "stopped"
    last_error: str | None = None


ZoneKind = Literal["work", "ignore", "restricted"]


class ZoneWindowInput(BaseModel):
    """The hours a restricted zone is armed.

    ``always`` is the default and the only shape a work or ignore zone has. ``hours`` needs a
    day list and two clock times; the window is read on the site's clock (Africa/Cairo), the
    same clock every alert timestamp is rendered in, and a window whose end is before its
    start runs past midnight.
    """

    mode: Literal["always", "hours"] = "always"
    days: list[int] = Field(default_factory=list)
    start: str | None = None
    end: str | None = None

    @field_validator("days")
    @classmethod
    def _known_weekdays(cls, value: list[int]) -> list[int]:
        if any(day < 1 or day > 7 for day in value):
            raise ValueError("Weekdays run from 1 (Monday) to 7 (Sunday)")
        return sorted(set(value))

    def to_window(self):
        """The validated window, or None for a zone armed round the clock."""
        from app.core.zone_windows import ALWAYS, HOURS, ZoneWindow, parse_clock

        if self.mode == ALWAYS:
            return None
        return ZoneWindow(
            mode=HOURS,
            days=tuple(self.days),
            start=parse_clock(self.start),
            end=parse_clock(self.end),
        )


# Derived from the palette itself: a colour the detector knows is a colour a zone may name,
# and one it does not is refused here rather than silently arming a zone nothing can match.
VestColour = Literal[tuple(VEST_COLOURS)]  # type: ignore[valid-type]


class ZoneCreate(BaseModel):
    """A work, ignore or restricted area drawn on one camera, points normalized to the frame."""

    name: str = Field(min_length=1, max_length=100)
    kind: ZoneKind
    polygon: list[list[float]]
    is_enabled: bool = True
    # Only a restricted zone takes hours: a work or ignore zone is a statement about ground,
    # not about time, and accepting a window there would promise something the gate never does.
    window: ZoneWindowInput | None = None
    # The authorisation layer: the vest colour this area allows, and how far from it still
    # counts as that colour. Only a restricted zone takes either.
    vest_colour: VestColour | None = None
    vest_tolerance_degrees: int | None = Field(default=None, ge=5, le=60)

    @field_validator("polygon")
    @classmethod
    def _valid_polygon(cls, value: list[list[float]]) -> list[list[float]]:
        from app.core.zones import normalize_polygon

        try:
            normalize_polygon(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return value

    @model_validator(mode="after")
    def _window_belongs_to_a_restricted_zone(self) -> ZoneCreate:
        if self.window is not None and self.kind != "restricted":
            raise ValueError("Only a restricted zone carries a window of hours")
        if self.window is not None:
            self.window.to_window()  # raises on an unreadable or contradictory window
        if (self.vest_colour is not None or self.vest_tolerance_degrees is not None) and (
            self.kind != "restricted"
        ):
            raise ValueError("Only a restricted zone carries a vest colour")
        if self.vest_tolerance_degrees is not None and self.vest_colour is None:
            raise ValueError("A tolerance needs a vest colour to apply to")
        return self


class ZoneUpdate(BaseModel):
    """Rename a zone, arm it or disarm it, or change the hours it is armed for.

    The polygon is not here on purpose: redrawing the ground an alert is measured on is a
    new zone, so it goes through create and delete and leaves an audit trail of both.
    """

    name: str | None = Field(default=None, min_length=1, max_length=100)
    is_enabled: bool | None = None
    window: ZoneWindowInput | None = None
    vest_colour: VestColour | None = None
    vest_tolerance_degrees: int | None = Field(default=None, ge=5, le=60)

    @model_validator(mode="after")
    def _readable_window(self) -> ZoneUpdate:
        if self.window is not None:
            self.window.to_window()
        return self


class ZoneWindowResponse(BaseModel):
    mode: str
    days: list[int] = Field(default_factory=list)
    start: str | None = None
    end: str | None = None
    # The same window in one Arabic sentence, so a list row does not have to compose it.
    summary: str = ""


class ZoneResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    camera_id: int
    name: str
    kind: str
    polygon: list[list[float]]
    is_enabled: bool
    # None for a work or ignore zone, and for a restricted zone armed round the clock.
    window: ZoneWindowResponse | None = None
    # The authorisation layer, when this zone names a vest colour.
    vest_colour: str | None = None
    vest_tolerance_degrees: int | None = None


class ZoneModeUpdate(BaseModel):
    zone_mode: Literal["silent", "whole_frame"]


class ZoneGateUpdate(BaseModel):
    zone_gate_mode: Literal["anchored", "unanchored", "off"]
