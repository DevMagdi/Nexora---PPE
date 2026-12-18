"""The Arabic shift report: what an inspector is shown, and what it refuses to claim."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.reports.shift import (
    HealthRow,
    ViolationRow,
    build_shift_report,
    render_shift_report_text,
    shift_window,
)


def _utc(local: datetime) -> datetime:
    """The database stores naive UTC; the report is built from those rows."""
    return local.astimezone(UTC).replace(tzinfo=None)


def test_the_evening_shift_crosses_midnight_without_losing_an_hour():
    start, end = shift_window("evening", date(2026, 12, 17))
    assert (start.year, start.month, start.day, start.hour) == (2026, 12, 17, 16)
    assert (end.year, end.month, end.day, end.hour) == (2026, 12, 18, 0)
    assert end - start == timedelta(hours=8)


def test_the_morning_and_night_shifts_stay_on_their_day():
    morning_start, morning_end = shift_window("morning", date(2026, 12, 17))
    night_start, night_end = shift_window("night", date(2026, 12, 17))
    assert (morning_start.day, morning_end.day) == (17, 17)
    assert (night_start.hour, night_end.hour) == (0, 8)
    assert morning_end - morning_start == timedelta(hours=8)


def test_an_unknown_shift_is_refused():
    with pytest.raises(ValueError):
        shift_window("afternoon", date(2026, 12, 17))


def test_the_report_counts_what_it_has_and_states_what_it_cannot_claim():
    day = date(2026, 12, 17)
    start, _ = shift_window("morning", day)
    rows = [
        ViolationRow(
            1,
            _utc(start + timedelta(minutes=30)),
            "CAM-001",
            "خط التعبئة",
            "NO-Hardhat",
            0.91,
            True,
        ),
        ViolationRow(
            2, _utc(start + timedelta(hours=1)), "CAM-001", "خط التعبئة", "NO-Hardhat", 0.88, True
        ),
        ViolationRow(
            3, _utc(start + timedelta(hours=2)), "CAM-002", None, "NO-Safety Vest", 0.70, False
        ),
    ]
    report = build_shift_report(
        site_name="مصنع العاشر",
        day=day,
        shift_key="morning",
        violations=rows,
        camera_names=["CAM-001", "CAM-002", "CAM-003"],
        health_events=[
            HealthRow(
                "CAM-003",
                "stream_lost",
                "لا يصل فيديو من الكاميرا منذ 3 دقائق.",
                _utc(start + timedelta(hours=1)),
            )
        ],
        generated_at=datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
    )

    assert report.total == 3
    assert dict(report.by_rule)["بدون خوذة سلامة"] == 2
    assert dict(report.by_zone)["خط التعبئة"] == 2
    assert dict(report.by_zone)["بلا منطقة"] == 1

    # Every camera of the site appears, including the one that caught nothing: a report that
    # only lists cameras with violations cannot show a blind camera.
    assert [row.camera for row in report.coverage] == ["CAM-001", "CAM-002", "CAM-003"]
    assert dict((row.camera, row.violations) for row in report.coverage)["CAM-001"] == 2

    joined = " | ".join(report.notes)
    assert "لا يتعرّف على هوية الأشخاص" in joined
    assert "بلا منطقة" in joined
    # A counted noun carries its own form: "1 من المخالفات" is not Arabic.
    assert "مخالفة واحدة بلا منطقة مسجّلة" in joined
    assert "1 من المخالفات" not in joined
    assert "CAM-003" in joined


def test_a_clean_shift_says_so_instead_of_showing_an_empty_table():
    report = build_shift_report(
        site_name="مصنع",
        day=date(2026, 12, 17),
        shift_key="night",
        violations=[],
        camera_names=["CAM-001"],
        health_events=[],
        generated_at=datetime(2026, 12, 17, 8, 0, tzinfo=UTC),
    )
    assert report.total == 0
    assert any("لا مخالفات مسجّلة" in note for note in report.notes)
    # A shift with nothing caught still states the identification limit.
    assert any("هوية الأشخاص" in note for note in report.notes)


def test_the_plain_text_version_carries_the_same_facts_as_the_screen():
    day = date(2026, 12, 17)
    start, _ = shift_window("morning", day)
    report = build_shift_report(
        site_name="مصنع العاشر",
        day=day,
        shift_key="morning",
        violations=[
            ViolationRow(
                7,
                _utc(start + timedelta(minutes=30)),
                "CAM-001",
                "خط التعبئة",
                "NO-Hardhat",
                0.91,
                True,
            )
        ],
        camera_names=["CAM-001"],
        health_events=[],
        generated_at=datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
    )
    text = render_shift_report_text(report)
    assert "مصنع العاشر" in text
    assert "الوردية الصباحية" in text
    assert "17 ديسمبر 2026" in text
    assert "بدون خوذة سلامة" in text
    assert "#7" in text
    assert "خط التعبئة" in text
    assert "لا يتعرّف على هوية الأشخاص" in text
    # The window reads as a sentence with both ends stated, because the evening shift ends
    # on the next calendar day and an inspector has to see that.
    assert report.window.startswith("من ") and " إلى " in report.window


def test_the_current_shift_follows_the_site_clock() -> None:
    from datetime import UTC, datetime

    from app.reports.shift import current_shift

    # 05:01 UTC is 07:01 in Cairo: the night shift, not the morning one.
    assert current_shift(datetime(2026, 12, 18, 5, 1, tzinfo=UTC)).key == "night"
    # 14:01 UTC is 16:01 in Cairo: the evening shift has just started.
    assert current_shift(datetime(2026, 12, 18, 14, 1, tzinfo=UTC)).key == "evening"
    # 06:01 UTC is 08:01 in Cairo: the morning shift has just started.
    assert current_shift(datetime(2026, 12, 18, 6, 1, tzinfo=UTC)).key == "morning"
