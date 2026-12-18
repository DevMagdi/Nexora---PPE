"""A camera restart is not a new shift.

Stopping and starting a camera, a dropped frame, or a reconnect used to wipe the checker's
per-camera state, so the cooldown went with it: a camera restarted ten seconds after an alert
delivered a second alert for the same incident, 45 seconds apart, and both went out. The
evidence window must be rebuilt from live frames after a restart; the fact that we already
told someone must not be forgotten.
"""

from __future__ import annotations

from app.core.detector import Detection
from app.core.violation_checker import (
    SUPPRESSED_BY_COOLDOWN,
    SUPPRESSED_BY_REARM,
    ViolationChecker,
)


def detection(name: str = "NO-Hardhat", confidence: float = 0.9) -> Detection:
    return Detection(0, name, confidence, 1, 1, 20, 20, source="model")


def clock(monkeypatch) -> list[float]:
    now = [100.0]
    monkeypatch.setattr("app.core.violation_checker.time.monotonic", lambda: now[0])
    return now


def test_cooldown_survives_a_camera_stop_and_start(monkeypatch):
    """The reproduction: alert, stop/start (reset), sustained evidence again inside 60 s."""
    now = clock(monkeypatch)
    checker = ViolationChecker(cooldown_seconds=60, persist_seconds=8)

    assert checker.check(1, [detection()], ["helmet"]) == []
    now[0] = 108
    assert len(checker.check(1, [detection()], ["helmet"])) == 1

    # The operator stops and starts the camera, or the source drops a frame and reconnects.
    checker.reset(1)

    # Frames keep arriving (well inside the staleness window) while the cooldown runs out.
    for moment in (115, 123, 131, 139, 147, 155, 163):
        now[0] = moment
        assert checker.check(1, [detection()], ["helmet"]) == [], (
            "a restart must not reset the cooldown"
        )

    # Once the cooldown has really elapsed, the rule alerts again as before.
    now[0] = 171
    assert len(checker.check(1, [detection()], ["helmet"])) == 1


def test_the_held_back_alert_is_counted_once_per_cooldown(monkeypatch):
    now = clock(monkeypatch)
    checker = ViolationChecker(cooldown_seconds=60, persist_seconds=8)
    checker.check(1, [detection()], ["helmet"])
    now[0] = 108
    assert len(checker.check(1, [detection()], ["helmet"])) == 1

    now[0] = 120
    checker.check(1, [detection()], ["helmet"])
    first = checker.drain_suppressions()
    assert [(item.camera_id, item.rule, item.reason) for item in first] == [
        (1, "helmet", SUPPRESSED_BY_COOLDOWN)
    ]

    # Every processed frame inside the same cooldown must not inflate the count.
    for step in range(1, 6):
        now[0] = 120 + step
        checker.check(1, [detection()], ["helmet"])
    assert checker.drain_suppressions() == []


def test_the_rearm_window_is_counted_as_its_own_reason(monkeypatch):
    now = clock(monkeypatch)
    checker = ViolationChecker(cooldown_seconds=60, persist_seconds=8, rearm_seconds=180)
    checker.check(1, [detection()], ["helmet"])
    now[0] = 108
    assert len(checker.check(1, [detection()], ["helmet"])) == 1

    now[0] = 109
    checker.check(1, [], ["helmet"])             # the incident cleared
    now[0] = 115
    checker.check(1, [detection()], ["helmet"])  # it comes back
    for moment in (123, 131, 139, 147, 155, 163, 171):
        now[0] = moment
        assert checker.check(1, [detection()], ["helmet"]) == []
    reasons = [item.reason for item in checker.drain_suppressions()]
    assert reasons == [SUPPRESSED_BY_COOLDOWN, SUPPRESSED_BY_REARM]

    # Only a real clearance of the rearm window lets the rule speak again, and frames keep
    # arriving throughout, so the evidence window is never rebuilt from a gap.
    for moment in range(179, 282, 8):
        now[0] = moment
        assert checker.check(1, [detection()], ["helmet"]) == []
    # 180 s after the incident cleared (t=109), and only then, the rule speaks again.
    now[0] = 289
    assert len(checker.check(1, [detection()], ["helmet"])) == 1


def test_a_restart_of_the_process_carries_the_cooldown_from_the_database(monkeypatch):
    """The in-memory ledger cannot survive a service restart; the manager seeds it from the
    newest violation of that camera and rule."""
    now = clock(monkeypatch)
    checker = ViolationChecker(cooldown_seconds=60, persist_seconds=8)
    checker.seed_last_delivery(1, "helmet", seconds_ago=10)

    checker.check(1, [detection()], ["helmet"])
    for moment in (108, 116, 124, 132, 140, 148):
        now[0] = moment
        assert checker.check(1, [detection()], ["helmet"]) == []

    now[0] = 156
    assert len(checker.check(1, [detection()], ["helmet"])) == 1


def test_forget_clears_the_ledger_when_a_camera_is_gone(monkeypatch):
    now = clock(monkeypatch)
    checker = ViolationChecker(cooldown_seconds=60, persist_seconds=8)
    checker.check(1, [detection()], ["helmet"])
    now[0] = 108
    assert len(checker.check(1, [detection()], ["helmet"])) == 1

    checker.forget(1)
    now[0] = 110
    checker.check(1, [detection()], ["helmet"])
    now[0] = 118
    assert len(checker.check(1, [detection()], ["helmet"])) == 1
