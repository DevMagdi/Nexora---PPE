"""Zone logic: where a PPE violation is allowed to count.

The defect this closes: alerts were frame-global, so any bare head anywhere in view
became a violation. That is how a classroom image produced four NO-Hardhat alerts on
children. Every test here states a rule an operator would expect from a painted zone.
"""

from __future__ import annotations

import pytest

from app.core.detector import Detection
from app.core.zones import (
    IGNORE_ZONE,
    SILENT,
    WHOLE_FRAME,
    WORK_ZONE,
    Zone,
    apply_zones,
    camera_mode,
    ground_point,
    normalize_polygon,
    point_in_polygon,
)

SQUARE = normalize_polygon([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)])
LEFT_HALF = normalize_polygon([(0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0)])
RIGHT_HALF = normalize_polygon([(0.5, 0.0), (1.0, 0.0), (1.0, 1.0), (0.5, 1.0)])


def person(x1: int, y1: int, x2: int, y2: int) -> Detection:
    return Detection(class_id=0, class_name="Person", confidence=0.9, x1=x1, y1=y1, x2=x2, y2=y2)


def no_hardhat(x1: int, y1: int, x2: int, y2: int, confidence: float = 0.64) -> Detection:
    return Detection(
        class_id=4, class_name="NO-Hardhat", confidence=confidence, x1=x1, y1=y1, x2=x2, y2=y2
    )


def hardhat(x1: int, y1: int, x2: int, y2: int) -> Detection:
    return Detection(class_id=2, class_name="Hardhat", confidence=0.8, x1=x1, y1=y1, x2=x2, y2=y2)


def test_polygon_must_be_a_normalized_triangle_or_bigger() -> None:
    with pytest.raises(ValueError, match="at least three points"):
        normalize_polygon([(0.0, 0.0), (1.0, 1.0)])
    with pytest.raises(ValueError, match="between 0 and 1"):
        normalize_polygon([(0.0, 0.0), (1.4, 0.0), (1.0, 1.0)])
    closed = normalize_polygon([(0.1, 0.1), (0.9, 0.1), (0.9, 0.9)])
    assert closed[0] == closed[-1]


def test_point_in_polygon_inside_outside_and_on_the_line() -> None:
    assert point_in_polygon((0.5, 0.5), SQUARE)
    assert not point_in_polygon((1.5, 0.5), SQUARE)
    # A worker standing exactly on the painted edge counts as inside.
    assert point_in_polygon((0.5, 0.0), LEFT_HALF)
    assert point_in_polygon((0.5, 1.0), RIGHT_HALF)
    assert not point_in_polygon((0.75, 0.5), LEFT_HALF)


def test_ground_point_is_the_bottom_centre_of_the_box() -> None:
    assert ground_point(100, 50, 200, 250, 640, 640) == pytest.approx((150 / 640, 250 / 640))


def test_no_zone_means_silent_for_a_new_camera() -> None:
    # The person stays (display evidence); the alert does not exist.
    detections = [person(100, 100, 200, 400), no_hardhat(120, 100, 180, 160)]
    kept = apply_zones(detections, [], 640, 640, SILENT)
    assert [d.class_name for d in kept] == ["Person"]


def test_no_zone_still_alerts_for_a_grandfathered_camera() -> None:
    detections = [person(100, 100, 200, 400), no_hardhat(120, 100, 180, 160)]
    kept = apply_zones(detections, [], 640, 640, WHOLE_FRAME)
    assert [d.class_name for d in kept] == ["Person", "NO-Hardhat"]


def test_a_bare_head_outside_the_work_zone_is_not_a_violation() -> None:
    """The classroom case: a person in frame but outside the zone produces no alert."""
    zones = [Zone(WORK_ZONE, LEFT_HALF)]
    # Person stands on the right, head box near the top right.
    detections = [person(400, 100, 500, 600), no_hardhat(420, 100, 480, 170)]
    kept = apply_zones(detections, zones, 640, 640, SILENT)
    assert [d.class_name for d in kept] == ["Person"]


def test_a_bare_head_inside_the_work_zone_is_a_violation() -> None:
    zones = [Zone(WORK_ZONE, LEFT_HALF)]
    detections = [person(100, 100, 200, 600), no_hardhat(120, 100, 180, 170)]
    kept = apply_zones(detections, zones, 640, 640, SILENT)
    assert [d.class_name for d in kept] == ["Person", "NO-Hardhat"]


def test_ignore_zone_beats_work_zone() -> None:
    zones = [Zone(WORK_ZONE, SQUARE), Zone(IGNORE_ZONE, LEFT_HALF)]
    inside_ignored = [person(100, 100, 200, 600), no_hardhat(120, 100, 180, 170)]
    assert [d.class_name for d in apply_zones(inside_ignored, zones, 640, 640, SILENT)] == [
        "Person"
    ]
    still_counted = [person(400, 100, 500, 600), no_hardhat(420, 100, 480, 170)]
    assert [d.class_name for d in apply_zones(still_counted, zones, 640, 640, SILENT)] == [
        "Person",
        "NO-Hardhat",
    ]


def test_positive_classes_and_persons_are_never_filtered_out() -> None:
    zones = [Zone(WORK_ZONE, LEFT_HALF)]
    detections = [person(400, 100, 500, 600), hardhat(420, 100, 480, 170)]
    assert [d.class_name for d in apply_zones(detections, zones, 640, 640, SILENT)] == [
        "Person",
        "Hardhat",
    ]


def test_a_negative_detection_with_no_person_is_dropped() -> None:
    zones = [Zone(WORK_ZONE, SQUARE)]
    assert apply_zones([no_hardhat(120, 100, 180, 170)], zones, 640, 640, SILENT) == []


def test_the_head_box_is_not_used_as_the_anchor() -> None:
    """A head box overlapping the zone must not carry a person who stands outside it."""
    zones = [Zone(WORK_ZONE, LEFT_HALF)]
    # Person stands on the right edge; only the helmet box crosses into the left half.
    detections = [person(300, 100, 360, 600), no_hardhat(280, 100, 320, 170)]
    assert [d.class_name for d in apply_zones(detections, zones, 640, 640, SILENT)] == ["Person"]


def test_camera_mode_resolution() -> None:
    assert camera_mode([], SILENT) == SILENT
    assert camera_mode([], WHOLE_FRAME) == WHOLE_FRAME
    assert camera_mode([Zone(WORK_ZONE, SQUARE)], WHOLE_FRAME) == "zoned"
    with pytest.raises(ValueError, match="Unknown camera zone mode"):
        camera_mode([], "sometimes")


@pytest.mark.anyio
async def test_start_camera_forwards_zones_to_the_worker(monkeypatch) -> None:
    """The API passed zones in, and the worker never saw them: the zone was accepted,
    stored, and ignored. This pins the hand-off, which no unit test of apply_zones can."""
    from unittest.mock import AsyncMock, MagicMock

    from app.camera.manager import CameraManager

    manager = CameraManager(detector=MagicMock())
    captured = {}

    async def fake_launch(camera_id, source_type, source_uri, enabled_classes=None, **kwargs):
        captured.update(kwargs)
        return True

    monkeypatch.setattr(manager, "_launch_camera", fake_launch)
    monkeypatch.setattr(manager, "_wait_for_first_frame", AsyncMock(return_value=False))
    zone = Zone(WORK_ZONE, LEFT_HALF)

    # The worker reports "no frame yet", which start_camera turns into a refusal; the
    # hand-off is what this test pins, so the raise is expected and ignored.
    with pytest.raises(ValueError):
        await manager.start_camera(
            7, "file", "/downloads/real-input/site-only.mp4", [], zones=[zone]
        )

    assert captured["zones"] == [zone]
    assert captured["zone_mode"] == "whole_frame"


def test_a_head_with_no_person_box_anywhere_near_it_is_dropped() -> None:
    """Zone gating needs an anchor. A bare head whose person the model missed cannot be
    placed inside a zone, so it is dropped rather than guessed - the trade-off is that
    recall on bare heads now depends on Person recall, and a camera with no zone at all
    (mode whole_frame) is the only path that keeps unanchored negatives."""
    zones = [Zone(WORK_ZONE, normalize_polygon([[0, 0], [1, 0], [1, 1], [0, 1]]))]
    head = no_hardhat(90, 100, 150, 160)
    assert apply_zones([head], zones, 640, 640, SILENT) == []
    # The same head is still reported by a grandfathered camera that has no zones.
    assert len(apply_zones([head], [], 640, 640, WHOLE_FRAME)) == 1
