"""The zone gate: what a camera does when it sees the vest but not the person.

Today a NO-Hardhat box with no Person box is dropped, so a camera that has stopped being
able to see at distance reports nothing and looks calm. The gate mode makes that a choice
per camera, and the honesty layer underneath makes the camera say it cannot see.
"""

from __future__ import annotations

import pytest

from app.camera.health import VISIBILITY_WINDOW_FRAMES, HealthTracker
from app.core.detector import Detection
from app.core.zones import (
    ANCHORED,
    GATE_OFF,
    UNANCHORED,
    Zone,
    apply_zones,
    normalize_polygon,
)

WHOLE_FRAME = Zone(
    kind="work", polygon=normalize_polygon([[0, 0], [1, 0], [1, 1], [0, 1]]), name="خط التعبئة"
)


def vest() -> Detection:
    return Detection(0, "NO-Hardhat", 0.9, 100, 100, 140, 150)


def person(x1: int = 60) -> Detection:
    return Detection(0, "Person", 0.9, x1, 80, x1 + 80, 200)


def test_the_default_gate_still_drops_a_ppe_box_with_no_person():
    """No site changes behaviour without somebody choosing it."""
    kept = apply_zones([vest()], [WHOLE_FRAME], 640, 480, "silent", ANCHORED)
    assert kept == []


def test_the_default_gate_still_names_the_zone_a_person_stands_in():
    kept = apply_zones([vest(), person()], [WHOLE_FRAME], 640, 480, "silent", ANCHORED)
    assert len(kept) == 2
    assert kept[0].zone == "خط التعبئة"
    assert kept[0].anchored is True


def test_unanchored_keeps_the_box_and_says_the_person_could_not_be_located():
    kept = apply_zones([vest()], [WHOLE_FRAME], 640, 480, "silent", UNANCHORED)
    assert len(kept) == 1
    # Flagged, and with no zone name: naming a zone would be a claim about where it is.
    assert kept[0].anchored is False
    assert kept[0].zone is None


def test_gate_off_applies_no_zone_at_all():
    outside = Zone(kind="work", polygon=normalize_polygon([[0, 0], [0.2, 0], [0.2, 0.2], [0, 0.2]]))
    kept = apply_zones([vest(), person()], [outside], 640, 480, "silent", GATE_OFF)
    assert len(kept) == 2
    assert kept[0].zone is None


def test_an_unknown_gate_mode_is_refused():
    with pytest.raises(ValueError, match="Unknown zone gate mode"):
        apply_zones([vest()], [WHOLE_FRAME], 640, 480, "silent", "sometimes")


def make_tracker() -> HealthTracker:
    tracker = HealthTracker(
        1, stale_seconds=20, min_width=960, min_height=540, drift_warn_seconds=60
    )
    tracker.note_frame(0.0, 1920, 1080)
    return tracker


def test_a_camera_that_sees_vests_but_no_people_says_so_and_says_it_once():
    tracker = make_tracker()
    events = []
    for _ in range(VISIBILITY_WINDOW_FRAMES):
        events += tracker.note_visibility(2, 0)

    assert len(events) == 1 and events[0].kind == "persons_not_detected"
    assert tracker.state(0.5) == "degraded"
    assert any("لا يُرصد أشخاص" in reason for reason in tracker.reasons(0.5))
    assert tracker.snapshot(0.5)["persons_not_detected"] is True

    # One announcement for one pattern, not one per frame.
    assert tracker.note_visibility(2, 0) == []

    # People are detected again: the camera clears itself.
    for _ in range(VISIBILITY_WINDOW_FRAMES):
        tracker.note_visibility(1, 1)
    assert tracker.state(0.5) == "ok"


def test_a_camera_that_reports_violations_on_people_is_not_degraded():
    """A normal site: the vest boxes come with the person that is wearing them."""
    tracker = make_tracker()
    for _ in range(VISIBILITY_WINDOW_FRAMES):
        tracker.note_visibility(1, 2)
    assert tracker.blind_to_persons is False
    assert tracker.state(0.5) == "ok"


# ---------------------------------------------------------------------------
# The phone message says the same thing the screen says
# ---------------------------------------------------------------------------


def test_the_alert_event_carries_the_unanchored_fact(monkeypatch):
    from app.core.violation_checker import ViolationChecker

    clock = [100.0]
    monkeypatch.setattr("app.core.violation_checker.time.monotonic", lambda: clock[0])
    checker = ViolationChecker(cooldown_seconds=1, persist_seconds=1)
    loose = vest()
    loose.anchored = False

    assert checker.check(1, [loose], ["helmet"]) == []
    clock[0] += 2
    events = checker.check(1, [loose], ["helmet"])
    assert events and events[0].anchored is False


def test_the_phone_message_says_the_box_could_not_be_tied_to_a_person():
    from app.alerts.arabic import render_violation_message

    def message(anchored: bool) -> str:
        return render_violation_message(
            violation_type="NO-Hardhat",
            camera_name="بوابة خط التعبئة",
            site_name="مصنع",
            zone=None,
            occurred_at=None,
            confidence=0.91,
            anchored=anchored,
        )

    loose = message(False)
    assert "لم يُربط هذا الصندوق بأي شخص" in loose
    # And a violation whose person was found says nothing extra: the line is evidence, not
    # boilerplate that would train a supervisor to ignore it.
    assert "لم يُربط" not in message(True)
