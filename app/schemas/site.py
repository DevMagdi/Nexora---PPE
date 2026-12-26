from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SiteKind = Literal["factory", "construction", "workshop", "warehouse", "industrial"]


class SiteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    # The same ceiling as sites.name: a plant that names itself with its trade name, branch
    # and governorate passes 100 characters, and a schema that refuses a name the database
    # holds is the product arguing with itself.
    name: str = Field(min_length=1, max_length=200)
    kind: SiteKind
    location: str = Field(default="", max_length=200)
    # The portfolio this site belongs to, as a label rather than an entity: the portfolio
    # owner's account carries the same key and reads exactly these sites. A registry with its
    # own table can come when someone needs one; a string is enough to make the role usable.
    portfolio: str | None = Field(default=None, max_length=80)


class SiteResponse(SiteCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime
