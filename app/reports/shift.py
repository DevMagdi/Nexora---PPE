"""The Arabic shift report an inspector will accept.

A Ministry of Labour inspector asks who, when, where, and what the state of the worker's
protection was. This module answers those in Arabic, in the site's own timezone, and it also
answers the question an inspector asks when a report looks too clean: which cameras could not
see during the shift, and what the system recorded about them.

Two things it deliberately does not do. It does not name a person, because the product does not
identify people and a report that implies otherwise would not survive one question. And it does
not hide the cameras that were blind, moved or on a clock that disagreed with the server,
because a report that only lists what was caught is the report an inspector stops trusting.

It holds no I/O: the route hands it rows and it returns the report, so the arithmetic that
decides what an inspector reads is testable without a database.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.alerts.arabic import (
    SITE_TIMEZONE,
    counted,
    format_site_day,
    format_site_time,
    site_zone,
    violation_label,
)
from app.core.head_state import HELMET, NO_HELMET, STATE_LABELS_AR, UNCERTAIN, HeadSummary


# Egypt runs three eight-hour shifts. The evening shift crosses midnight, which is exactly the
# kind of boundary a report gets wrong when the window is built by adding eight hours to a date.
@dataclass(frozen=True)
class Shift:
    key: str
    label: str
    start_hour: int
    end_hour: int  # exclusive; 24 means the shift ends at midnight


SHIFTS: dict[str, Shift] = {
    "morning": Shift("morning", "الوردية الصباحية", 8, 16),
    "evening": Shift("evening", "الوردية المسائية", 16, 24),
    "night": Shift("night", "الوردية الليلية", 0, 8),
}


def current_shift(now: datetime | None = None) -> Shift:
    """The shift a supervisor standing at the site is in right now.

    A report screen that opens on a fixed shift shows an empty report at the wrong hour and
    teaches the operator that the report is unreliable. The site's own clock decides.
    """
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    local = moment.astimezone(site_zone())
    return next(s for s in SHIFTS.values() if s.start_hour <= local.hour < s.end_hour)


def shift_window(shift_key: str, day: date) -> tuple[datetime, datetime]:
    """The shift's start and end in the site's timezone, aware, for that calendar day."""
    shift = SHIFTS.get(shift_key)
    if shift is None:
        raise ValueError(f"Unknown shift {shift_key!r}; expected one of {sorted(SHIFTS)}")
    zone = ZoneInfo(SITE_TIMEZONE)
    start = datetime(day.year, day.month, day.day, shift.start_hour, tzinfo=zone)
    end_day = day + timedelta(days=1) if shift.end_hour >= 24 else day
    end = datetime(end_day.year, end_day.month, end_day.day, shift.end_hour % 24, tzinfo=zone)
    return start, end


@dataclass(frozen=True)
class ViolationRow:
    """One violation as the report needs it, already resolved to names."""

    id: int
    occurred_at: datetime  # naive UTC, as stored
    camera_name: str
    zone: str | None
    rule: str
    confidence: float
    has_evidence: bool


@dataclass(frozen=True)
class HealthRow:
    """One camera-health event inside the shift window."""

    camera_name: str
    kind: str
    message: str
    occurred_at: datetime  # naive UTC


@dataclass(frozen=True)
class ReportLine:
    time: str
    camera: str
    zone: str
    rule: str
    confidence: str
    evidence: str


@dataclass(frozen=True)
class CoverageRow:
    camera: str
    violations: int
    notes: tuple[str, ...]


@dataclass(frozen=True)
class ShiftReport:
    site: str
    shift: str
    day: date
    day_label: str
    window: str
    generated_at: str
    lines: tuple[ReportLine, ...]
    by_rule: tuple[tuple[str, int], ...]
    by_zone: tuple[tuple[str, int], ...]
    coverage: tuple[CoverageRow, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)
    # What the shift's cameras could say about the heads they saw. Kept as its own block: an
    # inspector reads a violation list and a compliance figure differently, and an uncertain
    # head belongs to neither list without being hidden.
    head_states: HeadSummary = field(default_factory=HeadSummary)

    @property
    def total(self) -> int:
        return len(self.lines)


def _local(moment: datetime) -> datetime:
    """Stored timestamps are naive UTC; a report is read in the site's own time."""
    return moment.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(SITE_TIMEZONE))


def build_shift_report(
    *,
    site_name: str,
    day: date,
    shift_key: str,
    violations: list[ViolationRow],
    camera_names: list[str],
    health_events: list[HealthRow],
    generated_at: datetime,
    head_states: HeadSummary | None = None,
) -> ShiftReport:
    start, end = shift_window(shift_key, day)
    shift = SHIFTS[shift_key]

    ordered = sorted(violations, key=lambda row: row.occurred_at)
    lines = tuple(
        ReportLine(
            time=format_site_time(_local(row.occurred_at)),
            camera=row.camera_name,
            zone=row.zone or "بلا منطقة",
            rule=violation_label(row.rule),
            confidence=f"{round(row.confidence * 100)}%",
            evidence=f"#{row.id}" if row.has_evidence else f"#{row.id} (بلا صورة)",
        )
        for row in ordered
    )

    rule_counts: dict[str, int] = {}
    zone_counts: dict[str, int] = {}
    camera_counts: dict[str, int] = {}
    for row in ordered:
        rule_counts[violation_label(row.rule)] = rule_counts.get(violation_label(row.rule), 0) + 1
        zone = row.zone or "بلا منطقة"
        zone_counts[zone] = zone_counts.get(zone, 0) + 1
        camera_counts[row.camera_name] = camera_counts.get(row.camera_name, 0) + 1

    events_by_camera: dict[str, list[str]] = {}
    for event in health_events:
        events_by_camera.setdefault(event.camera_name, []).append(
            f"{format_site_time(_local(event.occurred_at))} — {event.message}"
        )

    coverage = tuple(
        CoverageRow(
            camera=name,
            violations=camera_counts.get(name, 0),
            notes=tuple(events_by_camera.get(name, ())),
        )
        for name in camera_names
    )

    notes: list[str] = [
        "النظام لا يتعرّف على هوية الأشخاص: يُسجَّل الحدث بالمكان والوقت وصورة الدليل، "
        "ولا يُنسب إلى اسم.",
    ]
    unzoned = sum(1 for row in ordered if not row.zone)
    if unzoned:
        notes.append(
            f"{counted(unzoned, 'violation')} بلا منطقة مسجّلة؛ راجع صورها قبل اعتمادها في التقرير."
        )
    if not ordered:
        notes.append("لا مخالفات مسجّلة في هذه الوردية.")
    heads = head_states or HeadSummary()
    if heads.uncertain:
        # The sentence a supervisor needs, and the one an inspector would otherwise read as a
        # gap: these heads were seen and could not be read, so they are neither a violation
        # nor a clean record, and no rate in this report includes them.
        notes.append(
            f"{counted(heads.uncertain, 'head')} غير محسومة: رؤوس ظهرت بغطاء لا يميّزه الوزن "
            "عن خوذة (طاقية أو قبعة قماش أو حجاب). لا تُحسب ضمن نسبة الالتزام ولا تُعدّ "
            "مخالفة، وتحتاج مراجعة بشرية على الكاميرا نفسها."
        )
    silent = [row.camera for row in coverage if row.notes]
    if silent:
        notes.append(
            "كاميرات سجّلت أحداثًا صحية في هذه الوردية (انقطاع بث أو تغيّر زاوية أو فرق ساعة): "
            + "، ".join(silent)
            + ". الفترات التي لم تكن ترى فيها لا تُعدّ فترات سليمة."
        )

    return ShiftReport(
        site=site_name,
        shift=shift.label,
        day=day,
        day_label=format_site_day(day),
        window=f"من {format_site_time(start)} إلى {format_site_time(end)}",
        generated_at=format_site_time(generated_at),
        lines=lines,
        by_rule=tuple(sorted(rule_counts.items(), key=lambda item: (-item[1], item[0]))),
        by_zone=tuple(sorted(zone_counts.items(), key=lambda item: (-item[1], item[0]))),
        coverage=coverage,
        notes=tuple(notes),
        head_states=heads,
    )


def render_shift_report_text(report: ShiftReport) -> str:
    """The same report as plain Arabic text, for a phone, an email or a printed fallback."""
    lines = [
        f"تقرير وردية — {report.site}",
        f"{report.shift} — {report.day_label}",
        f"{report.window}",
        f"عدد المخالفات: {report.total}",
        "",
        "المخالفات:",
    ]
    if report.lines:
        lines += [
            f"- {row.time} | {row.camera} | {row.zone} | {row.rule} | ثقة {row.confidence} | {row.evidence}"
            for row in report.lines
        ]
    else:
        lines.append("- لا مخالفات مسجّلة.")
    lines += ["", "تغطية الكاميرات:"]
    for row in report.coverage:
        lines.append(f"- {row.camera}: {row.violations} مخالفة")
        for note in row.notes:
            lines.append(f"    {note}")
    lines += ["", "حالة الخوذة على الرؤوس المرصودة:"]
    heads = report.head_states
    if heads.total:
        for state in (HELMET, NO_HELMET, UNCERTAIN):
            lines.append(f"- {STATE_LABELS_AR[state]}: {heads.counts[state]}")
        if heads.rate is None:
            lines.append("- نسبة الالتزام: لا تُحسب (لم يمكن الحكم على أي رأس).")
        else:
            lines.append(
                f"- نسبة الالتزام: {round(heads.rate * 100)}% من "
                f"{heads.counted} رأسًا أمكن الحكم عليها؛ غير المحسوم خارج الحساب."
            )
    else:
        lines.append("- لا رؤوس مسجّلة في هذه الوردية.")
    lines += ["", "ملاحظات:"] + [f"- {note}" for note in report.notes]
    lines += ["", f"أُنشئ التقرير: {report.generated_at}"]
    return "\n".join(lines)


__all__ = [
    "SHIFTS",
    "CoverageRow",
    "HealthRow",
    "ReportLine",
    "Shift",
    "ShiftReport",
    "ViolationRow",
    "build_shift_report",
    "render_shift_report_text",
    "shift_window",
]
