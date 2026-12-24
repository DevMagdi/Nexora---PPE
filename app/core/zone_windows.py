"""When a restricted zone is armed: round the clock, or only inside a window of hours.

A restricted area is not always restricted. A store room is open to the packing crew from
08:00 to 16:00 and off limits to everyone at night; a loading bay is closed while the crane
works. So a restricted zone carries an optional window, and the window is read on the site's
own clock - the same clock every alert timestamp is rendered in - because "outside working
hours" has to mean the hours the operator means.

Two rules the operators actually rely on:

- the window includes its start minute and excludes its end minute, so 08:00-16:00 and
  16:00-24:00 do not both claim 16:00;
- a window whose end is before its start runs past midnight. 22:00-06:00 armed on Friday
  starts on Friday at 22:00 and ends on Saturday at 06:00, and the day list names the day
  the window starts on. This is the shape a night shift needs, and getting it wrong would
  either silence the zone at 23:00 or arm it all day Saturday.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

from app.alerts.arabic import SITE_TIMEZONE

ALWAYS = "always"
HOURS = "hours"
WINDOW_MODES: tuple[str, ...] = (ALWAYS, HOURS)

# ISO weekdays: 1 is Monday and 7 is Sunday, which is what a supervisor's rota means by
# "the working week" in Egypt (Sunday to Thursday).
ISO_WEEKDAYS = (1, 2, 3, 4, 5, 6, 7)


def parse_clock(value: str | None) -> time:
    """`22:00` to a time. A stored window that cannot be read is a real error, not a default."""
    text = str(value or "").strip()
    parts = text.split(":")
    # An HTML time input sends HH:MM, and HH:MM:SS when it is given a step of a second. A
    # window is measured in minutes, so a zero seconds field is accepted and anything else
    # is refused rather than rounded to a time the operator did not choose.
    if len(parts) == 3 and parts[2] in ("00", "0"):
        parts = parts[:2]
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ValueError(f"A window time is HH:MM, not {text!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"A window time is between 00:00 and 23:59, not {text!r}")
    return time(hour, minute)


def format_clock(value: time) -> str:
    return f"{value.hour:02d}:{value.minute:02d}"


@dataclass(frozen=True)
class ZoneWindow:
    """The hours a restricted zone is armed. ``always`` carries no days and no hours."""

    mode: str = ALWAYS
    days: tuple[int, ...] = ()
    start: time | None = None
    end: time | None = None
    timezone: str = SITE_TIMEZONE

    def __post_init__(self) -> None:
        if self.mode not in WINDOW_MODES:
            raise ValueError(f"Unknown window mode {self.mode!r}; expected always or hours")
        if self.mode == ALWAYS:
            if self.days or self.start is not None or self.end is not None:
                raise ValueError("An always-on zone takes no days and no hours")
            return
        if not self.days:
            raise ValueError("An hours window needs at least one day")
        if any(day not in ISO_WEEKDAYS for day in self.days):
            raise ValueError("Weekdays run from 1 (Monday) to 7 (Sunday)")
        if self.start is None or self.end is None:
            raise ValueError("An hours window needs a start and an end")
        if self.start == self.end:
            raise ValueError(
                "A window that starts and ends at the same minute is either all day or "
                "nothing; use always for a zone that is always armed"
            )

    @classmethod
    def round_the_clock(cls) -> ZoneWindow:
        return cls()

    @property
    def wraps_midnight(self) -> bool:
        return (
            self.mode == HOURS
            and self.start is not None
            and self.end is not None
            and (self.start > self.end)
        )

    def armed(self, moment: datetime | None = None) -> bool:
        """True when the zone is armed at this instant. Naive datetimes are UTC, as stored."""
        if self.mode == ALWAYS:
            return True
        local = to_zone(moment, self.timezone)
        weekday = local.isoweekday()
        current = time(local.hour, local.minute)
        assert self.start is not None and self.end is not None  # validated in __post_init__
        if self.start < self.end:
            return weekday in self.days and self.start <= current < self.end
        # Past midnight: the tail of the window belongs to the day it started on.
        previous = 7 if weekday == 1 else weekday - 1
        return (weekday in self.days and current >= self.start) or (
            previous in self.days and current < self.end
        )


def to_zone(moment: datetime | None, timezone: str = SITE_TIMEZONE) -> datetime:
    instant = moment or datetime.now(UTC)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    return instant.astimezone(ZoneInfo(timezone))


def window_from_row(row) -> ZoneWindow | None:
    """The window stored on one camera_zones row, or None for a zone armed round the clock.

    None and ``always`` mean the same thing to the detector, so a row written before this
    column existed (or by an older client) is armed rather than silently disarmed.
    """
    mode = getattr(row, "window_mode", None) or ALWAYS
    if mode != HOURS:
        return None
    days = getattr(row, "window_days", None) or []
    return ZoneWindow(
        mode=HOURS,
        days=tuple(sorted({int(day) for day in days})),
        start=parse_clock(getattr(row, "window_start", None)),
        end=parse_clock(getattr(row, "window_end", None)),
    )


def describe(window: ZoneWindow | None) -> str:
    """The window in the words a supervisor set it in, for a list row or an alert."""
    if window is None or window.mode == ALWAYS:
        return "على مدار اليوم"
    assert window.start is not None and window.end is not None
    days = ", ".join(_DAY_NAMES[day] for day in window.days)
    return f"{days} من {format_clock(window.start)} إلى {format_clock(window.end)}"


_DAY_NAMES = {
    1: "الاثنين",
    2: "الثلاثاء",
    3: "الأربعاء",
    4: "الخميس",
    5: "الجمعة",
    6: "السبت",
    7: "الأحد",
}


__all__ = [
    "ALWAYS",
    "HOURS",
    "ISO_WEEKDAYS",
    "WINDOW_MODES",
    "ZoneWindow",
    "describe",
    "format_clock",
    "parse_clock",
    "to_zone",
    "window_from_row",
]
