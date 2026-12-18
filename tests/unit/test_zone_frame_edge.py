"""A worker whose feet are cut off by the bottom of the frame still counts.

Measured on a real stream: a person box ending at y=719 of a 720-pixel frame gives a
ground point of 0.999, while a hand-drawn zone bottom edge sat at 0.99. The point was
outside the polygon, so every PPE detection on that worker was dropped and no alert
ever fired, with nothing anywhere saying why. The model was right; the geometry was not.
"""

from __future__ import annotations

from app.core.detector import Detection
from app.core.zones import IGNORE_ZONE, WORK_ZONE, Zone, apply_zones

FRAME_W, FRAME_H = 1280, 720


def person(x1: int, y1: int, x2: int, y2: int) -> Detection:
    return Detection(class_id=0, class_name="Person", confidence=0.86, x1=x1, y1=y1, x2=x2, y2=y2)


def no_hardhat(x1: int, y1: int, x2: int, y2: int, confidence: float = 0.95) -> Detection:
    return Detection(
        class_id=4, class_name="NO-Hardhat", confidence=confidence, x1=x1, y1=y1, x2=x2, y2=y2
    )


def zone_bottom_at(bottom: float, kind: str = WORK_ZONE, name: str = "خط الخياطة") -> Zone:
    return Zone(
        kind=kind,
        polygon=((0.02, 0.1), (0.98, 0.1), (0.98, bottom), (0.02, bottom), (0.02, 0.1)),
        name=name,
    )


# The measured boxes from the garment stream, frame 1280x720.
CUT_OFF_PERSON = (531, 25, 1125, 719)
HEAD = (641, 38, 876, 324)


def test_cut_off_worker_inside_a_zone_drawn_just_inside_the_edge_still_alerts() -> None:
    kept = apply_zones(
        [person(*CUT_OFF_PERSON), no_hardhat(*HEAD)],
        [zone_bottom_at(0.99)],
        FRAME_W,
        FRAME_H,
        "silent",
        "anchored",
    )
    negatives = [d for d in kept if d.class_name == "NO-Hardhat"]
    assert len(negatives) == 1, "the alert on a worker cut off by the frame bottom was dropped"
    assert negatives[0].zone == "خط الخياطة"


def test_the_tolerance_does_not_reach_a_zone_that_stops_short_of_the_edge() -> None:
    kept = apply_zones(
        [person(*CUT_OFF_PERSON), no_hardhat(*HEAD)],
        [zone_bottom_at(0.90)],
        FRAME_W,
        FRAME_H,
        "silent",
        "anchored",
    )
    assert [d for d in kept if d.class_name == "NO-Hardhat"] == []


def test_a_person_away_from_the_frame_edge_is_still_judged_by_the_polygon_alone() -> None:
    # Ground point y = 0.05: above the zone's top edge at 0.10, and not on a frame edge,
    # so the tolerance cannot reach it and the detection stays dropped.
    outsider = person(100, 20, 300, 36)
    kept = apply_zones(
        [outsider, no_hardhat(120, 22, 220, 34)],
        [zone_bottom_at(0.99)],
        FRAME_W,
        FRAME_H,
        "silent",
        "anchored",
    )
    assert [d for d in kept if d.class_name == "NO-Hardhat"] == []


def test_an_ignore_zone_at_the_frame_edge_still_ignores_the_cut_off_worker() -> None:
    kept = apply_zones(
        [person(*CUT_OFF_PERSON), no_hardhat(*HEAD)],
        [zone_bottom_at(0.99, kind=IGNORE_ZONE, name="الممر")],
        FRAME_W,
        FRAME_H,
        "silent",
        "anchored",
    )
    assert [d for d in kept if d.class_name == "NO-Hardhat"] == []


def bottom_edge_zone(left: float, right: float, kind: str = WORK_ZONE, name: str = "منطقة") -> Zone:
    """A zone whose bottom edge runs along the frame bottom from left to right."""
    return Zone(
        kind=kind,
        polygon=((left, 0.1), (right, 0.1), (right, 0.99), (left, 0.99), (left, 0.1)),
        name=name,
    )


def person_grounded_at(x_centre: int, y2: int = 719) -> Detection:
    return person(x_centre - 100, 25, x_centre + 100, y2)


# Two zones on the same bottom edge, far apart, and a worker standing between them.
LEFT_ZONE = bottom_edge_zone(0.0, 0.30, name="يسار")
RIGHT_ZONE = bottom_edge_zone(0.70, 1.0, name="يمين")
BETWEEN = 640  # ground point x = 0.500
UNDER_RIGHT = 1088  # ground point x = 0.850


def test_a_worker_between_two_disjoint_zones_is_not_inside_either() -> None:
    kept = apply_zones(
        [person_grounded_at(BETWEEN), no_hardhat(560, 40, 720, 320)],
        [LEFT_ZONE, RIGHT_ZONE],
        FRAME_W,
        FRAME_H,
        "silent",
        "anchored",
    )
    assert [d for d in kept if d.class_name == "NO-Hardhat"] == []


def test_a_worker_under_the_zone_that_reaches_the_edge_is_kept_and_named() -> None:
    kept = apply_zones(
        [person_grounded_at(UNDER_RIGHT), no_hardhat(1010, 40, 1170, 320)],
        [LEFT_ZONE, RIGHT_ZONE],
        FRAME_W,
        FRAME_H,
        "silent",
        "anchored",
    )
    negatives = [d for d in kept if d.class_name == "NO-Hardhat"]
    assert len(negatives) == 1
    assert negatives[0].zone == "يمين"


def test_an_ignore_zone_at_one_corner_does_not_excuse_a_worker_at_the_other() -> None:
    kept = apply_zones(
        [person_grounded_at(UNDER_RIGHT), no_hardhat(1010, 40, 1170, 320)],
        [RIGHT_ZONE, bottom_edge_zone(0.0, 0.20, kind=IGNORE_ZONE, name="الممر")],
        FRAME_W,
        FRAME_H,
        "silent",
        "anchored",
    )
    assert [d.class_name for d in kept if d.class_name == "NO-Hardhat"] == ["NO-Hardhat"]
