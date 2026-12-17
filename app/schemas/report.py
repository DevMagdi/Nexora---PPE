"""Shift reports: the Arabic record an inspector reads."""

from __future__ import annotations

from pydantic import BaseModel


class ReportLine(BaseModel):
    time: str
    camera: str
    zone: str
    rule: str
    confidence: str
    evidence: str


class CountRow(BaseModel):
    label: str
    count: int


class CoverageRow(BaseModel):
    camera: str
    violations: int
    notes: list[str]


class ShiftReportResponse(BaseModel):
    site: str
    site_id: int
    shift: str
    shift_key: str
    day: str
    day_label: str
    window: str
    generated_at: str
    total: int
    lines: list[ReportLine]
    by_rule: list[CountRow]
    by_zone: list[CountRow]
    coverage: list[CoverageRow]
    notes: list[str]
    # The same report as plain Arabic text, for a phone, an email or a printed fallback.
    text: str
