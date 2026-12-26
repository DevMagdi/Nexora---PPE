"""Work zones: a PPE violation only counts where work actually happens.

A no-helmet model fires on any bare head in frame: visitors, drivers, cleaners, a
teacher in a classroom. Without a zone, every one of those becomes an alert, and an
operator switches the system off. This module owns the whole decision in one place so
the frame loop only has to call it:

- polygons are normalized 0..1 so a resolution change cannot silently move a zone,
- membership is decided on the person's ground point (bottom-centre of the Person box),
  never on the head box, because the head box of a person outside the zone can still
  overlap it,
- ignore zones win over work zones,
- a camera with no work zone follows its own mode: `whole_frame` (grandfathered cameras,
  still alerts, and the UI has to say so) or `silent` (new cameras, no zone no alert).

The third kind, a restricted zone, is not part of that PPE decision at all: any person
inside it is an alert whatever they are wearing, so it is evaluated separately in
`app/core/restricted.py`. It is defined here so one polygon vocabulary serves the whole
product. An ignore zone never silences a restricted zone - they answer different questions,
and letting one cancel the other would leave a forbidden area that looks watched and is not.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.core.logging import get_logger
from app.core.zone_windows import ZoneWindow, window_from_row

logger = get_logger(__name__)

WORK_ZONE = "work"
IGNORE_ZONE = "ignore"
RESTRICTED_ZONE = "restricted"
ZONE_KINDS: tuple[str, ...] = (WORK_ZONE, IGNORE_ZONE, RESTRICTED_ZONE)

# What a camera does with a PPE box that has no person box to anchor it to a zone. This is
# a separate axis from zone_mode: zone_mode says what happens when nobody drew a zone, the
# gate says what happens to a PPE detection whose person could not be found.
ANCHORED = "anchored"
UNANCHORED = "unanchored"
GATE_OFF = "off"
GATE_MODES = (ANCHORED, UNANCHORED, GATE_OFF)

WHOLE_FRAME = "whole_frame"
SILENT = "silent"
ZONED = "zoned"

Point = tuple[float, float]
Polygon = tuple[Point, ...]

_EPSILON = 1e-9


@dataclass(frozen=True)
class Zone:
    """One zone on one camera, with points normalized to the frame (0..1)."""

    kind: str
    polygon: Polygon
    # The name a supervisor gave the area. It travels with the violation so the alert
    # on their phone says "خط التعبئة", not "المنطقة 3".
    name: str = ""
    # When a restricted zone is armed. None means round the clock, which is what a work or
    # ignore zone is by definition: neither has hours.
    window: ZoneWindow | None = None
    # The vest colour this restricted area allows, and how far from it still counts as that
    # colour. None means the authorisation layer is off for this zone.
    vest_colour: str | None = None
    vest_tolerance_degrees: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in ZONE_KINDS:
            raise ValueError(
                f"Unknown zone kind {self.kind!r}; expected one of {', '.join(ZONE_KINDS)}"
            )
        if self.window is not None and self.kind != RESTRICTED_ZONE:
            raise ValueError("Only a restricted zone carries a window of hours")
        if self.vest_colour is not None and self.kind != RESTRICTED_ZONE:
            raise ValueError("Only a restricted zone carries a vest colour")


def zone_from_row(row) -> Zone:
    """One stored ``camera_zones`` row as the Zone the frame loop reads.

    Every field a zone can carry has to travel from the row, and it has to travel the same
    way from every place that builds one. The console start, the push after a zone edit and
    the service restart each built this list on their own, and they did not agree: the start
    dropped the name, and later the hours and the vest colour. A restricted zone without its
    window is not a smaller zone, it is an armed one, so two paths that disagree here
    disagree about whether a closed area is closed.

    Kept in one place for that reason: a caller that wants a zone from a row does not get to
    choose which of its fields matter.
    """
    window = None
    if getattr(row, "kind", "") == RESTRICTED_ZONE:
        # Only a restricted zone carries hours. A row that somehow has a window on another
        # kind is still loaded armed round the clock, rather than refusing to start a camera
        # over a bad row.
        window = window_from_row(row)
    return Zone(
        kind=row.kind,
        polygon=normalize_polygon(row.polygon),
        name=row.name,
        window=window,
        vest_colour=getattr(row, "vest_colour", None),
        vest_tolerance_degrees=getattr(row, "vest_tolerance_degrees", None),
    )


def normalize_polygon(points: Iterable[Sequence[float]]) -> Polygon:
    """Validate a zone polygon: at least a triangle, every point inside the frame."""
    polygon: list[Point] = []
    for point in points:
        if len(point) != 2:
            raise ValueError("A zone point needs exactly two values (x, y)")
        x, y = float(point[0]), float(point[1])
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError("Zone points are normalized: every value must be between 0 and 1")
        polygon.append((x, y))
    if len(polygon) < 3:
        raise ValueError("A zone needs at least three points")
    if polygon[0] != polygon[-1]:
        polygon.append(polygon[0])
    if len(set(polygon)) < 3:
        raise ValueError("A zone needs three distinct points")
    return tuple(polygon)


def ground_point(x1: int, y1: int, x2: int, y2: int, frame_width: int, frame_height: int) -> Point:
    """Bottom-centre of a box, normalized: where the person stands."""
    if frame_width <= 0 or frame_height <= 0:
        raise ValueError("Frame size must be positive")
    x = (min(x1, x2) + max(x1, x2)) / 2 / frame_width
    y = max(y1, y2) / frame_height
    return (min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0))


def point_in_polygon(point: Point, polygon: Polygon) -> bool:
    """Ray casting, with the boundary counted as inside.

    A worker standing exactly on the painted line of a zone is inside it; that is the
    reading an operator expects when they draw the line.
    """
    x, y = point
    inside = False
    for index in range(len(polygon) - 1):
        x1, y1 = polygon[index]
        x2, y2 = polygon[index + 1]
        if _on_segment(x, y, x1, y1, x2, y2):
            return True
        if (y1 > y) != (y2 > y):
            intersection = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < intersection:
                inside = not inside
    return inside


def _on_segment(x: float, y: float, x1: float, y1: float, x2: float, y2: float) -> bool:
    cross = (x - x1) * (y2 - y1) - (y - y1) * (x2 - x1)
    if abs(cross) > 1e-9:
        return False
    return (
        min(x1, x2) - _EPSILON <= x <= max(x1, x2) + _EPSILON
        and min(y1, y2) - _EPSILON <= y <= max(y1, y2) + _EPSILON
    )


# A worker walking towards the camera has no visible feet: the detector's box ends on the
# bottom edge of the frame, so the ground point is the frame edge itself (measured: a person
# box ending at y=719 of 720 gives a ground point of 0.999). A zone drawn by hand lands a
# percent or two inside that edge (measured: 0.99), and the two never meet, so every alert
# on that worker is dropped without a trace.
#
# The fallback below is deliberately local. It does not ask "does this zone touch the frame
# edge somewhere", because a zone hugging one corner would then excuse a worker at the
# opposite corner. It asks which span of that edge the zone actually occupies, and only a
# ground point inside that span (plus the tolerance) counts. A person away from a frame edge
# is judged by the polygon alone, exactly as before. At 720p the tolerance is 14 pixels.
EDGE_TOLERANCE = 0.02

_BOTTOM, _TOP, _LEFT, _RIGHT = "bottom", "top", "left", "right"


def _spans_on_edge(polygon: Polygon, edge: str) -> list[tuple[float, float]]:
    """The stretches of one frame edge that the polygon lies along, in edge coordinates.

    A polygon is closed (last point repeats the first), so consecutive pairs are its sides.
    """
    spans: list[tuple[float, float]] = []
    for index in range(len(polygon) - 1):
        (x1, y1), (x2, y2) = polygon[index], polygon[index + 1]
        if edge is _BOTTOM:
            on_edge = y1 >= 1.0 - EDGE_TOLERANCE and y2 >= 1.0 - EDGE_TOLERANCE
            span = (min(x1, x2), max(x1, x2))
        elif edge is _TOP:
            on_edge = y1 <= EDGE_TOLERANCE and y2 <= EDGE_TOLERANCE
            span = (min(x1, x2), max(x1, x2))
        elif edge is _LEFT:
            on_edge = x1 <= EDGE_TOLERANCE and x2 <= EDGE_TOLERANCE
            span = (min(y1, y2), max(y1, y2))
        else:
            on_edge = x1 >= 1.0 - EDGE_TOLERANCE and x2 >= 1.0 - EDGE_TOLERANCE
            span = (min(y1, y2), max(y1, y2))
        if on_edge:
            spans.append(span)
    return spans


def _edge_of(point: Point) -> tuple[str, float] | None:
    """Which frame edge the point is sitting on, and where along that edge."""
    x, y = point
    if y >= 1.0 - EDGE_TOLERANCE:
        return _BOTTOM, x
    if y <= EDGE_TOLERANCE:
        return _TOP, x
    if x <= EDGE_TOLERANCE:
        return _LEFT, y
    if x >= 1.0 - EDGE_TOLERANCE:
        return _RIGHT, y
    return None


def inside_zone(point: Point, polygon: Polygon) -> bool:
    """Zone membership, with the cut-off-worker case counted as inside.

    Everything not on a frame edge is decided by the polygon alone, exactly as before.
    """
    if point_in_polygon(point, polygon):
        return True
    edge = _edge_of(point)
    if edge is None:
        return False
    name, position = edge
    return any(
        low - EDGE_TOLERANCE <= position <= high + EDGE_TOLERANCE
        for low, high in _spans_on_edge(polygon, name)
    )


def camera_mode(zones: Sequence[Zone], configured_mode: str) -> str:
    """Resolve what a camera actually does with the zones it has."""
    if configured_mode not in (WHOLE_FRAME, SILENT):
        raise ValueError(f"Unknown camera zone mode {configured_mode!r}")
    if any(zone.kind == WORK_ZONE for zone in zones):
        return ZONED
    return configured_mode


def _box_iou(first, second) -> float:
    ix1, iy1 = max(first.x1, second.x1), max(first.y1, second.y1)
    ix2, iy2 = min(first.x2, second.x2), min(first.y2, second.y2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    intersection = (ix2 - ix1) * (iy2 - iy1)
    union = (first.x2 - first.x1) * (first.y2 - first.y1) + (second.x2 - second.x1) * (
        second.y2 - second.y1
    )
    return intersection / union if union else 0.0


def owning_person(detection, persons):
    """The Person box a PPE detection belongs to: best overlap, else containing centre."""
    best, best_iou = None, 0.0
    for person in persons:
        overlap = _box_iou(detection, person)
        if overlap > best_iou:
            best, best_iou = person, overlap
    if best is not None:
        return best
    centre_x = (detection.x1 + detection.x2) / 2
    centre_y = (detection.y1 + detection.y2) / 2
    for person in persons:
        if person.x1 <= centre_x <= person.x2 and person.y1 <= centre_y <= person.y2:
            return person
    return None


def apply_zones(
    detections,
    zones: Sequence[Zone],
    frame_width: int,
    frame_height: int,
    configured_mode: str = SILENT,
    gate_mode: str = ANCHORED,
):
    """Drop negative-class detections that do not belong to a person inside a work zone.

    Person and positive-class detections are returned untouched: they are evidence for
    display and for conflict resolution, not alerts. A negative detection with no owning
    person is dropped, because there is nothing to anchor it to a zone.
    """
    if gate_mode not in GATE_MODES:
        raise ValueError(f"Unknown zone gate mode {gate_mode!r}")
    mode = camera_mode(zones, configured_mode)
    if mode == WHOLE_FRAME or gate_mode == GATE_OFF:
        # Gate off: the zones are not applied at all. A camera whose geometry nobody trusts
        # still alerts, and its alerts name no zone, because naming one would be a claim.
        return list(detections)

    work = [zone for zone in zones if zone.kind == WORK_ZONE]
    ignore = [zone for zone in zones if zone.kind == IGNORE_ZONE]
    persons = [d for d in detections if d.class_name == "Person"]

    kept = []
    for detection in detections:
        if not detection.class_name.upper().startswith("NO-"):
            kept.append(detection)
            continue
        if mode == SILENT:
            continue
        # Deliberately geometric: Detection.person_index indexes the pre-resolve list, so
        # reading it here would silently point at the wrong box. A negative detection with
        # no person box over or around it is dropped, which is the honest answer: with no
        # person there is nothing to place inside a zone.
        person = owning_person(detection, persons)
        if person is None:
            if gate_mode == UNANCHORED:
                # Kept and flagged rather than dropped: the camera sees the PPE and cannot
                # resolve the person it belongs to, and the alert says which of the two it is.
                detection.anchored = False
                kept.append(detection)
            continue
        point = ground_point(person.x1, person.y1, person.x2, person.y2, frame_width, frame_height)
        if any(inside_zone(point, zone.polygon) for zone in ignore):
            continue
        containing = [zone for zone in work if inside_zone(point, zone.polygon)]
        if not containing:
            continue
        # The first work zone that contains the person names the incident. Overlapping
        # work zones are the operator's drawing choice; the alert still needs one name.
        detection.zone = containing[0].name or None
        kept.append(detection)
    return kept


def dropped_by_gate(raw_detections, kept_detections) -> int:
    """How many negative-class detections the gate discarded in this frame.

    apply_zones keeps the objects it accepts and drops the rest, so identity is the
    cheapest honest way to count what it threw away. This number is the only trace that
    an alert existed and was discarded, and it is what makes a badly drawn zone visible.
    """
    kept = {id(detection) for detection in kept_detections}
    return sum(
        1
        for detection in raw_detections
        if detection.class_name.upper().startswith("NO-") and id(detection) not in kept
    )


# ---------------------------------------------------------------------------
# Two zones that disagree
# ---------------------------------------------------------------------------
#
# A restricted zone and an ignore zone drawn over the same ground are two instructions that
# cannot both hold: one says every person here is an alert, the other says nothing here is.
# The detector resolves it the only way that cannot hide a forbidden area - the restricted
# zone still alerts - but the operator has to be told their drawing contradicts itself,
# because whichever way it resolved, one of their two intentions is not being carried out.


def _orientation(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _segments_cross(first: tuple[Point, Point], second: tuple[Point, Point]) -> bool:
    (ax, ay), (bx, by) = first
    (cx, cy), (dx, dy) = second
    d1 = _orientation(ax, ay, bx, by, cx, cy)
    d2 = _orientation(ax, ay, bx, by, dx, dy)
    d3 = _orientation(cx, cy, dx, dy, ax, ay)
    d4 = _orientation(cx, cy, dx, dy, bx, by)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


def _strictly_inside(point: Point, polygon: Polygon) -> bool:
    """Inside the polygon, with the painted line itself counting as outside.

    Zone membership counts the boundary as inside, which is what an operator standing on the
    line expects. Overlap detection must not: two zones drawn side by side share that line,
    and calling adjacent areas a contradiction would warn about a correct drawing every time.
    """
    x, y = point
    for index in range(len(polygon) - 1):
        x1, y1 = polygon[index]
        x2, y2 = polygon[index + 1]
        if _on_segment(x, y, x1, y1, x2, y2):
            return False
    return point_in_polygon(point, polygon)


def polygons_overlap(first: Polygon, second: Polygon) -> bool:
    """True when two polygons share ground: a vertex inside the other, or edges crossing."""
    for polygon, other in ((first, second), (second, first)):
        for point in polygon[:-1]:
            if _strictly_inside(point, other):
                return True
    for index in range(len(first) - 1):
        for other_index in range(len(second) - 1):
            if _segments_cross(
                (first[index], first[index + 1]), (second[other_index], second[other_index + 1])
            ):
                return True
    return False


def zone_conflicts(zones: Sequence[Zone]) -> list[tuple[str, str]]:
    """Restricted/ignore pairs drawn over the same ground, named for the operator."""
    restricted = [zone for zone in zones if zone.kind == RESTRICTED_ZONE]
    ignored = [zone for zone in zones if zone.kind == IGNORE_ZONE]
    return [
        (zone.name or "منطقة محظورة", other.name or "منطقة تجاهل")
        for zone in restricted
        for other in ignored
        if polygons_overlap(zone.polygon, other.polygon)
    ]


def report_zone_conflicts(camera_id: int, zones: Sequence[Zone]) -> None:
    """Tell the operator, once per pair, that two of this camera's zones disagree.

    A restricted zone over an ignore zone is two instructions that cannot both hold, and the
    product resolves it the only way that cannot hide a forbidden area: the restricted alert
    still fires. What it must not do is resolve it quietly - the operator's own drawing is
    wrong and only they can fix it.

    Every path that loads a camera's zones calls this: the console start, the push after an
    edit, and the service restart. It used to be logged on the push alone, so a contradictory
    drawing that was already saved when a camera started, or that came back with the service,
    stayed silent until somebody happened to edit a zone on that camera.
    """
    for restricted, ignored in zone_conflicts(zones):
        logger.warning(
            "Camera %d: restricted zone %s overlaps ignore zone %s; the restricted alert still "
            "fires and the drawing needs fixing",
            camera_id,
            restricted,
            ignored,
        )
