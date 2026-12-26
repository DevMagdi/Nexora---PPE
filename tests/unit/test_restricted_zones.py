"""Restricted zones: a place nobody may stand in, armed on the hours the site says.

The user's request: "لو في منطقة محظورة وحد غير المصرح ليهم دخل فيها يدي تنبيه". This build
answers the first half of it - the area, the alert, and the hours it is armed - and not the
second: nothing here identifies who the person is.

Every test states a rule a supervisor would expect from a painted restricted area.
"""

from __future__ import annotations

from datetime import UTC, datetime, time

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.alert_sounds import DEFAULT_ALERT_SOUNDS, alert_type_catalogue, alert_type_keys
from app.core.detector import Detection
from app.core.restricted import (
    RESTRICTED_VIOLATION_TYPE,
    RestrictedEntryChecker,
    armed_zones,
    restricted_entries,
)
from app.core.zone_windows import HOURS, ZoneWindow, window_from_row
from app.core.zones import (
    IGNORE_ZONE,
    RESTRICTED_ZONE,
    WORK_ZONE,
    Zone,
    apply_zones,
    normalize_polygon,
    zone_conflicts,
    zone_from_row,
)
from app.db.models import Camera

FRAME = (1280, 720)
LEFT_HALF = normalize_polygon([(0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0)])
RIGHT_HALF = normalize_polygon([(0.5, 0.0), (1.0, 0.0), (1.0, 1.0), (0.5, 1.0)])
SQUARE = normalize_polygon([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)])


def person(x1: int, y1: int, x2: int, y2: int, confidence: float = 0.83) -> Detection:
    return Detection(
        class_id=0, class_name="Person", confidence=confidence, x1=x1, y1=y1, x2=x2, y2=y2
    )


def restricted(name: str = "مخزن المواد الكيميائية", window: ZoneWindow | None = None) -> Zone:
    return Zone(kind=RESTRICTED_ZONE, polygon=LEFT_HALF, name=name, window=window)


# ---------------------------------------------------------------------------
# The geometry: who is inside a restricted area
# ---------------------------------------------------------------------------


def test_a_person_standing_inside_the_polygon_is_an_entry() -> None:
    entries = restricted_entries([person(100, 100, 300, 700)], [restricted()], *FRAME)
    assert len(entries) == 1
    assert entries[0].zone == "مخزن المواد الكيميائية"
    assert entries[0].confidence == pytest.approx(0.83)


def test_a_person_outside_the_polygon_is_not_an_entry() -> None:
    # Ground point on the right half, polygon on the left half.
    assert restricted_entries([person(800, 100, 1100, 700)], [restricted()], *FRAME) == []


def test_the_ground_point_decides_not_the_head_box() -> None:
    # A tall box whose head overlaps the polygon but whose feet are on the other side of the
    # line: the person is standing outside, so nothing fires. This is the rule the work-zone
    # gate already uses, and the same mistake would send a supervisor to the wrong corner.
    tall = person(600, 0, 700, 700)
    assert restricted_entries([tall], [restricted()], *FRAME) == []


def test_no_ppe_evidence_is_needed_to_raise_an_entry() -> None:
    # A person in a full helmet and vest is still inside a place nobody may enter.
    entries = restricted_entries(
        [person(100, 100, 300, 700)],
        [restricted()],
        *FRAME,
    )
    assert len(entries) == 1


def test_a_work_zone_is_not_a_restricted_zone() -> None:
    work = Zone(kind=WORK_ZONE, polygon=LEFT_HALF, name="خط التعبئة")
    assert restricted_entries([person(100, 100, 300, 700)], [work], *FRAME) == []
    assert armed_zones([work]) == []


# ---------------------------------------------------------------------------
# The two kinds of zone must not cancel each other
# ---------------------------------------------------------------------------


def test_an_ignore_zone_does_not_silence_a_restricted_zone() -> None:
    zones = [
        restricted(),
        Zone(kind=IGNORE_ZONE, polygon=SQUARE, name="منطقة تجاهل"),
    ]
    entries = restricted_entries([person(100, 100, 300, 700)], zones, *FRAME)
    assert [entry.zone for entry in entries] == ["مخزن المواد الكيميائية"]


def test_an_ignore_zone_still_silences_ppe_inside_it() -> None:
    # The other half of the same drawing: the ignore zone keeps its own meaning for PPE, so
    # adding a restricted zone did not change what counts as a PPE violation anywhere.
    from app.core.detector import Detection as Det

    zones = [Zone(kind=IGNORE_ZONE, polygon=SQUARE, name="منطقة تجاهل")]
    no_vest = Det(
        class_id=5, class_name="NO-Safety Vest", confidence=0.8, x1=150, y1=200, x2=280, y2=690
    )
    kept = apply_zones([person(100, 100, 300, 700), no_vest], zones, *FRAME)
    assert all(detection.class_name != "NO-Safety Vest" for detection in kept)


def test_a_restricted_zone_over_an_ignore_zone_is_reported_as_a_conflict() -> None:
    zones = [
        restricted(),
        Zone(kind=IGNORE_ZONE, polygon=LEFT_HALF, name="منطقة تجاهل"),
    ]
    assert zone_conflicts(zones) == [("مخزن المواد الكيميائية", "منطقة تجاهل")]


def test_zones_that_do_not_touch_are_not_a_conflict() -> None:
    zones = [
        restricted(),
        Zone(kind=IGNORE_ZONE, polygon=RIGHT_HALF, name="منطقة تجاهل"),
    ]
    assert zone_conflicts(zones) == []


# ---------------------------------------------------------------------------
# The window: armed only on the hours the site set
# ---------------------------------------------------------------------------

NIGHT = ZoneWindow(
    mode=HOURS,
    days=(5,),  # Friday
    start=time(22, 0),
    end=time(6, 0),
)


def _cairo(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    from zoneinfo import ZoneInfo

    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo("Africa/Cairo"))


def test_a_zone_armed_round_the_clock_is_always_armed() -> None:
    assert ZoneWindow().armed(_cairo(2026, 12, 25, 3))
    assert ZoneWindow().armed(_cairo(2026, 12, 25, 15))


def test_a_night_window_is_armed_at_night_and_silent_by_day() -> None:
    assert NIGHT.armed(_cairo(2026, 12, 25, 23, 0))  # Friday 23:00
    assert NIGHT.armed(_cairo(2026, 12, 26, 5, 0))  # Saturday 05:00, tail of Friday night
    assert not NIGHT.armed(_cairo(2026, 12, 25, 12, 0))  # Friday noon, the shift is in
    assert not NIGHT.armed(_cairo(2026, 12, 26, 7, 0))  # Saturday morning, after the window
    assert not NIGHT.armed(_cairo(2026, 12, 24, 23, 0))  # Thursday night, wrong day


def test_a_day_window_excludes_its_end_minute() -> None:
    shift = ZoneWindow(mode=HOURS, days=(1,), start=time(8, 0), end=time(16, 0))
    assert shift.armed(_cairo(2026, 12, 21, 8, 0))
    assert shift.armed(_cairo(2026, 12, 21, 15, 59))
    assert not shift.armed(_cairo(2026, 12, 21, 16, 0))


def test_a_disarmed_zone_raises_nothing() -> None:
    daytime = _cairo(2026, 12, 25, 12, 0)
    assert (
        restricted_entries([person(100, 100, 300, 700)], [restricted(window=NIGHT)], *FRAME) == []
    )
    assert (
        restricted_entries(
            [person(100, 100, 300, 700)], [restricted(window=NIGHT)], *FRAME, moment=daytime
        )
        == []
    )


def test_an_armed_zone_raises_the_entry() -> None:
    moment = _cairo(2026, 12, 25, 23, 0)
    entries = restricted_entries(
        [person(100, 100, 300, 700)], [restricted(window=NIGHT)], *FRAME, moment=moment
    )
    assert [entry.zone for entry in entries] == ["مخزن المواد الكيميائية"]


def test_a_window_must_make_sense() -> None:
    with pytest.raises(ValueError, match="at least one day"):
        ZoneWindow(mode=HOURS, days=(), start=time(8, 0), end=time(16, 0))
    with pytest.raises(ValueError, match="same minute"):
        ZoneWindow(mode=HOURS, days=(1,), start=time(8, 0), end=time(8, 0))
    with pytest.raises(ValueError, match="Monday"):
        ZoneWindow(mode=HOURS, days=(9,), start=time(8, 0), end=time(16, 0))
    with pytest.raises(ValueError, match="no days"):
        ZoneWindow(mode="always", days=(1,), start=time(8, 0), end=time(16, 0))


def test_a_clock_time_from_a_time_input_is_read() -> None:
    from app.core.zone_windows import parse_clock

    assert parse_clock("22:00") == time(22, 0)
    assert parse_clock("22:00:00") == time(22, 0)
    with pytest.raises(ValueError, match="HH:MM"):
        parse_clock("22:00:30")


def test_a_zone_row_without_a_window_is_armed() -> None:
    class Row:
        window_mode = "always"
        window_days = None
        window_start = None
        window_end = None

    assert window_from_row(Row()) is None


def test_a_stored_window_comes_back_as_it_was_set() -> None:
    class Row:
        window_mode = "hours"
        window_days = [5, 6]
        window_start = "22:00"
        window_end = "06:00"

    window = window_from_row(Row())
    assert window is not None
    assert window.days == (5, 6)
    assert window.start == time(22, 0)
    assert window.end == time(6, 0)


def test_a_zone_row_reaches_the_frame_loop_with_every_field_it_was_stored_with() -> None:
    """A stored row becomes a Zone in exactly one place, and nothing is left behind.

    The console start, the push after a zone edit and the service restart each used to build
    this list themselves, and they did not agree: the start dropped the zone's name, and
    later its hours and its vest colour. A restricted zone without its hours is not a zone
    with fewer options, it is an armed one - which is how a zone closed between 03:00 and
    03:30 alerted at 00:22.
    """

    class Row:
        kind = RESTRICTED_ZONE
        polygon = [[0.0, 0.0], [0.5, 0.0], [0.5, 1.0], [0.0, 1.0]]
        name = "مخزن المواد الكيميائية"
        window_mode = HOURS
        window_days = [6, 7]
        window_start = "03:00"
        window_end = "03:30"
        vest_colour = "yellow"
        vest_tolerance_degrees = 12

    zone = zone_from_row(Row())
    assert zone.name == "مخزن المواد الكيميائية"
    assert zone.polygon == normalize_polygon(Row.polygon)
    assert zone.window is not None
    assert zone.window.days == (6, 7)
    assert zone.window.start == time(3, 0)
    assert zone.window.end == time(3, 30)
    assert zone.vest_colour == "yellow"
    assert zone.vest_tolerance_degrees == 12
    # Read, not assumed: this zone is disarmed at 00:22 Cairo and armed at 03:10.
    assert not zone.window.armed(datetime(2026, 12, 26, 22, 22, tzinfo=UTC))
    assert zone.window.armed(datetime(2026, 12, 27, 1, 10, tzinfo=UTC))


def test_a_work_zone_row_is_armed_round_the_clock_even_with_a_stray_window() -> None:
    """A work zone has no hours, so a stray window on its row must not arm or disarm it.

    A bad row is a reason to say so, never a reason to refuse to start the camera or to
    change what the gate does with the ground it describes.
    """

    class Row:
        kind = WORK_ZONE
        polygon = [[0.0, 0.0], [0.5, 0.0], [0.5, 1.0], [0.0, 1.0]]
        name = "خط التعبئة"
        window_mode = HOURS
        window_days = [1]
        window_start = "03:00"
        window_end = "03:30"

    zone = zone_from_row(Row())
    assert zone.window is None
    assert zone.kind == WORK_ZONE


# ---------------------------------------------------------------------------
# The repeat rules: sustained presence, one alert, and a rearm
# ---------------------------------------------------------------------------


def _entry(zone: str = "المخزن") -> object:
    from app.core.restricted import RestrictedEntry

    return RestrictedEntry(zone=zone, confidence=0.9)


def test_a_single_frame_does_not_alert() -> None:
    checker = RestrictedEntryChecker(cooldown_seconds=60, persist_seconds=8)
    assert checker.check(7, [_entry()], now=0.0) == []
    # One frame at t=0 and nothing after it: a person walking past the line.
    assert checker.check(7, [], now=9.0) == []


def test_sustained_presence_alerts_once_and_names_the_zone() -> None:
    checker = RestrictedEntryChecker(cooldown_seconds=60, persist_seconds=8)
    assert checker.check(7, [_entry()], now=0.0) == []
    events = checker.check(7, [_entry()], now=8.0)
    assert len(events) == 1
    event = events[0]
    assert event.camera_id == 7
    assert event.violation_type == RESTRICTED_VIOLATION_TYPE
    assert event.zone == "المخزن"
    assert event.occurred_at is not None


def test_one_person_standing_there_is_one_alert_not_one_per_frame() -> None:
    checker = RestrictedEntryChecker(cooldown_seconds=60, persist_seconds=8)
    checker.check(7, [_entry()], now=0.0)
    assert len(checker.check(7, [_entry()], now=8.0)) == 1
    for moment in (9.0, 20.0, 40.0, 60.0):
        assert checker.check(7, [_entry()], now=moment) == []


def test_the_incident_has_to_clear_before_it_alerts_again() -> None:
    checker = RestrictedEntryChecker(cooldown_seconds=10, persist_seconds=0, rearm_seconds=30)
    assert len(checker.check(7, [_entry()], now=0.0)) == 1
    # Still there, past the cooldown: the rule has not cleared, so nothing new is sent.
    assert checker.check(7, [_entry()], now=15.0) == []
    assert checker.check(7, [], now=20.0) == []
    # Back inside before the rearm window has passed: still nothing, one incident is one alert.
    assert checker.check(7, [_entry()], now=35.0) == []
    # Long enough after the clear, a new entry is a new alert.
    assert len(checker.check(7, [_entry()], now=60.0)) == 1


def test_each_zone_keeps_its_own_timer() -> None:
    checker = RestrictedEntryChecker(cooldown_seconds=60, persist_seconds=0)
    first = checker.check(7, [_entry("المخزن")], now=0.0)
    second = checker.check(7, [_entry("غرفة الكاشير")], now=0.0)
    assert [event.zone for event in first] == ["المخزن"]
    assert [event.zone for event in second] == ["غرفة الكاشير"]


def test_a_camera_that_was_moved_starts_its_evidence_again() -> None:
    from app.core.config import settings

    checker = RestrictedEntryChecker(cooldown_seconds=0, persist_seconds=8)
    checker.check(7, [_entry()], now=0.0)
    # A long gap, as if the frame loop stopped: the old evidence must not count.
    stale_after = settings.CAMERA_FRAME_STALE_SECONDS + 1
    assert checker.check(7, [_entry()], now=stale_after) == []


def test_a_delivery_from_before_the_restart_holds_the_cooldown() -> None:
    import time as _time

    checker = RestrictedEntryChecker(cooldown_seconds=60, persist_seconds=0)
    base = _time.monotonic()
    checker.seed_last_delivery(7, "المخزن", seconds_ago=5)
    assert checker.check(7, [_entry("المخزن")], now=base) == []
    assert checker.check(7, [_entry("المخزن")], now=base + 61) != []


# ---------------------------------------------------------------------------
# The alert is a real alert type: named, soundable, filterable
# ---------------------------------------------------------------------------


def test_the_restricted_entry_is_a_known_alert_type_with_a_sound() -> None:
    assert RESTRICTED_VIOLATION_TYPE in alert_type_keys()
    assert DEFAULT_ALERT_SOUNDS[RESTRICTED_VIOLATION_TYPE] == "alarm"
    labels = {item["key"]: item for item in alert_type_catalogue()}
    assert labels[RESTRICTED_VIOLATION_TYPE]["label_ar"] == "دخول منطقة محظورة"


def test_the_alert_message_says_what_it_is() -> None:
    from app.alerts.arabic import render_violation_message

    message = render_violation_message(
        violation_type=RESTRICTED_VIOLATION_TYPE,
        camera_name="كاميرا المخزن",
        site_name="مصنع النصر",
        zone="مخزن المواد الكيميائية",
        occurred_at=datetime(2026, 12, 24, 18, 0, tzinfo=UTC),
    )
    assert message.splitlines()[0] == "⛔ دخول منطقة محظورة"
    assert "مخزن المواد الكيميائية" in message
    assert "كاميرا المخزن" in message
    # It is not announced as a PPE violation: the response a supervisor makes is different.
    assert "مخالفة سلامة" not in message


# ---------------------------------------------------------------------------
# The API: a supervisor can draw it, arm it and change the hours
# ---------------------------------------------------------------------------


async def _camera(db_session: AsyncSession) -> Camera:
    camera = Camera(
        name="Restricted camera",
        source_type="file",
        source_uri="/downloads/real-input/site-only.mp4",
        enabled_classes=["NO-Hardhat"],
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    return camera


async def test_a_restricted_zone_is_created_and_comes_back_with_its_window(
    test_client, db_session: AsyncSession
) -> None:
    camera = await _camera(db_session)
    payload = {
        "name": "مخزن المواد الكيميائية",
        "kind": "restricted",
        "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.9], [0.1, 0.9]],
        "window": {"mode": "hours", "days": [5, 6], "start": "22:00", "end": "06:00"},
    }
    created = await test_client.post(f"/api/v1/cameras/{camera.id}/zones", json=payload)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["kind"] == "restricted"
    assert body["window"]["mode"] == "hours"
    assert body["window"]["days"] == [5, 6]
    assert body["window"]["start"] == "22:00"

    listed = await test_client.get(f"/api/v1/cameras/{camera.id}/zones")
    assert listed.status_code == 200
    assert listed.json()[0]["window"]["end"] == "06:00"


async def test_a_work_zone_cannot_carry_a_window(test_client, db_session: AsyncSession) -> None:
    camera = await _camera(db_session)
    payload = {
        "name": "خط التعبئة",
        "kind": "work",
        "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.9], [0.1, 0.9]],
        "window": {"mode": "hours", "days": [1], "start": "08:00", "end": "16:00"},
    }
    response = await test_client.post(f"/api/v1/cameras/{camera.id}/zones", json=payload)
    assert response.status_code == 422


async def test_an_unreadable_window_is_refused(test_client, db_session: AsyncSession) -> None:
    camera = await _camera(db_session)
    payload = {
        "name": "المخزن",
        "kind": "restricted",
        "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.9], [0.1, 0.9]],
        "window": {"mode": "hours", "days": [1], "start": "25:00", "end": "06:00"},
    }
    response = await test_client.post(f"/api/v1/cameras/{camera.id}/zones", json=payload)
    assert response.status_code == 422


async def test_the_hours_can_be_changed_without_redrawing_the_zone(
    test_client, db_session: AsyncSession
) -> None:
    camera = await _camera(db_session)
    created = await test_client.post(
        f"/api/v1/cameras/{camera.id}/zones",
        json={
            "name": "المخزن",
            "kind": "restricted",
            "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.9], [0.1, 0.9]],
        },
    )
    zone_id = created.json()["id"]
    assert created.json()["window"] is None

    patched = await test_client.patch(
        f"/api/v1/cameras/{camera.id}/zones/{zone_id}",
        json={"window": {"mode": "hours", "days": [1, 2], "start": "18:00", "end": "06:00"}},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["window"]["days"] == [1, 2]
    assert patched.json()["polygon"] == created.json()["polygon"]
