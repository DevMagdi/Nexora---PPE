"""What the system can honestly say about a worker's head: helmet, no helmet, or uncertain.

The defect this module exists for is a false-compliance signal. On a head covered by a cap, a
cloth cap or a hijab the shipped checkpoint frequently emits a ``Hardhat`` box: measured on 81
labelled heads (``docs/accuracy/head-covering-2026-12-18.json``), 15 of the 28 covered heads
showed a ``Hardhat`` at or above the display threshold. A screen or a report that reads "a
Hardhat box was displayed" therefore tells a supervisor a worker is compliant when the worker
is not, and a false compliance signal is worse than a miss: a miss costs an alert, a false
compliance signal stops anyone looking.

So a person's head has three states, not two. ``helmet`` is reserved for evidence the
checkpoint can actually support: a hardhat box that sits on the head region with a confidence
in the band where a real hardhat was measured, and no negative evidence on the same head.
Everything else that is not an explicit violation is ``uncertain`` - a state a supervisor can
act on, and one that no reader may count as compliant (``HeadSummary`` owns that arithmetic so
no screen, report or export can do it differently).

The rule is ``assess_heads`` with its thresholds as module constants, so a checkpoint trained
with a covered-head class replaces this file and nothing else. Until that checkpoint exists
this is a heuristic that reduces false compliance; it does not remove it, and the measurement
behind every threshold is in ``docs/HEAD_STATE.md``.

Nothing here fabricates a detection. A person with no helmet evidence at all is ``uncertain``:
not ``helmet``, and not ``no_helmet`` either, because an unseen item is not an observed
violation and the product does not invent one.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.core.ppe import canonical_class_name

if TYPE_CHECKING:
    from app.core.detector import Detection

HELMET = "helmet"
NO_HELMET = "no_helmet"
UNCERTAIN = "uncertain"
# The closed vocabulary. Nothing else may be stored or counted as a head state.
HEAD_STATES: tuple[str, str, str] = (HELMET, NO_HELMET, UNCERTAIN)

# Why a head came out the way it did. A code, translated by the screen, so the supervisor can
# tell "we saw a cap and no helmet" from "the hardhat box was on the worker's chest".
REASON_NEGATIVE = "negative_evidence"
REASON_HELMET = "helmet_on_head"
REASON_OFF_HEAD = "helmet_off_head"
REASON_WEAK = "helmet_evidence_weak"
REASON_NONE = "no_helmet_evidence"

STATE_LABELS_AR = {
    HELMET: "خوذة",
    NO_HELMET: "بدون خوذة",
    UNCERTAIN: "غير محسوم",
}

REASON_LABELS_AR = {
    REASON_NEGATIVE: "دليل صريح على غياب الخوذة",
    REASON_HELMET: "خوذة على الرأس بثقة كافية",
    REASON_OFF_HEAD: "صندوق خوذة لا يستقر على الرأس",
    REASON_WEAK: "دليل خوذة أضعف من الحد",
    REASON_NONE: "لا دليل على خوذة",
}

# The top of a person box that counts as the head region. 0.22 is the fraction
# ``scripts/measure_head_covering.py`` measured with, so the product and the measurement that
# tuned it use the same geometry instead of two numbers that drift apart.
HEAD_REGION_FRACTION = 0.22

# The band a hardhat box must reach before the head may be called ``helmet``. Chosen on the 81
# labelled heads in ``docs/accuracy/head-covering-2026-12-18.json``, where the two
# distributions overlap and no threshold separates them: real hardhats score from 0.51 and
# covered heads score up to 0.84. At 0.80, 1 of the 28 covered heads still reads as helmet
# (down from 15) and 5 of the 25 genuinely helmeted heads are confirmed, the other 20 becoming
# ``uncertain``. At 0.70 the split is 7 of 28 and 12 of 25; at 0.85 it is 0 of 28 and 2 of 25.
# False compliance is the direction this product refuses, so the default leans to the safe
# side and this one number is what a site moves if it prefers fewer uncertain heads. The whole
# table is in ``docs/HEAD_STATE.md`` and reproduced by ``scripts/tune_head_state_band.py``.
HELMET_SURE_CONFIDENCE = 0.80

# The rule sees only explicit negative evidence at the product's own alert floor, because
# ``resolve_ppe_conflicts`` drops every ``NO-*`` box below it before this module runs. That is
# also why the helmet verdict is safe from contradiction: no genuinely helmeted head in the
# labelled set scored above 0.323 on ``NO-Hardhat``, so a head that does carry a real negative
# box never reaches the helmet branch.

# A hardhat box has to be mostly inside the head region, and of a plausible helmet size
# relative to the worker, before it may speak for the head. These two are plausibility gates
# rather than tuned numbers: the labelled artifact stores one confidence per head, not the box
# geometry, so no threshold here was fitted. They are deliberately loose, because their job is
# to reject a box on the chest or a box the size of the torso, not to discriminate.
HEAD_REGION_MIN_CONTAINMENT = 0.50
HELMET_HEIGHT_MIN_RATIO = 0.04
HELMET_HEIGHT_MAX_RATIO = 0.40

# How often a camera writes one tally sample. A frame loop runs at several frames a second and
# counting every frame would make the numbers a function of the frame rate, not of the crew.
SAMPLE_INTERVAL_SECONDS = 60.0


@dataclass(frozen=True)
class HeadReading:
    """One person's head in one frame, with the evidence that decided it."""

    person_index: int
    state: str
    confidence: float
    reason: str
    box: tuple[int, int, int, int]

    @property
    def is_compliant(self) -> bool:
        """Only a confirmed helmet is compliance. Uncertain is never compliance."""
        return self.state == HELMET


@dataclass(frozen=True)
class HeadAssessment:
    """Every person in one frame, in person order."""

    readings: tuple[HeadReading, ...]

    @property
    def counts(self) -> dict[str, int]:
        counts = dict.fromkeys(HEAD_STATES, 0)
        for reading in self.readings:
            counts[reading.state] += 1
        return counts

    @property
    def summary(self) -> HeadSummary:
        counts = self.counts
        return HeadSummary(counts[HELMET], counts[NO_HELMET], counts[UNCERTAIN])

    @property
    def uncertain(self) -> tuple[HeadReading, ...]:
        return tuple(reading for reading in self.readings if reading.state == UNCERTAIN)


@dataclass(frozen=True)
class HeadSummary:
    """The three counts, and the only place a compliance rate may be computed.

    ``counted`` is the compliance denominator and it holds helmets and explicit violations
    only. ``uncertain`` is reported beside the rate, never inside it: a head the system could
    not read is not evidence either way, and a rate that folded it in would be a claim the
    weights cannot support. When nothing was counted the rate is ``None`` rather than zero or
    one, so a screen has to show "no figure" instead of inventing a number.
    """

    helmet: int = 0
    no_helmet: int = 0
    uncertain: int = 0

    @property
    def counts(self) -> dict[str, int]:
        return {HELMET: self.helmet, NO_HELMET: self.no_helmet, UNCERTAIN: self.uncertain}

    @property
    def total(self) -> int:
        return self.helmet + self.no_helmet + self.uncertain

    @property
    def counted(self) -> int:
        return self.helmet + self.no_helmet

    @property
    def rate(self) -> float | None:
        """Helmets over counted heads. ``None`` when nothing could be counted."""
        if self.counted <= 0:
            return None
        return self.helmet / self.counted

    def as_dict(self) -> dict:
        return {
            "helmet": self.helmet,
            "no_helmet": self.no_helmet,
            "uncertain": self.uncertain,
            "total": self.total,
            "counted": self.counted,
            "rate": self.rate,
            "states": list(HEAD_STATES),
        }


def summarise_tallies(rows: Iterable[Sequence[int]]) -> HeadSummary:
    """Add stored ``(helmet, no_helmet, uncertain)`` rows into one summary.

    One function for the dashboard, the shift report and the export, so the three of them
    cannot disagree about whether an uncertain head was counted.
    """
    helmet = no_helmet = uncertain = 0
    for row in rows:
        values = list(row)
        helmet += int(values[0] or 0)
        no_helmet += int(values[1] or 0)
        uncertain += int(values[2] or 0)
    return HeadSummary(helmet, no_helmet, uncertain)


def _intersection(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return width * height


def _box(detection: Detection) -> tuple[float, float, float, float]:
    return (
        float(detection.x1),
        float(detection.y1),
        float(detection.x2),
        float(detection.y2),
    )


def head_region(person: Detection) -> tuple[float, float, float, float]:
    """The top ``HEAD_REGION_FRACTION`` of a person box, in frame coordinates."""
    x1, y1, x2, y2 = _box(person)
    return (x1, y1, x2, y1 + HEAD_REGION_FRACTION * max(0.0, y2 - y1))


def _centre_inside(
    box: tuple[float, float, float, float], region: tuple[float, float, float, float]
) -> bool:
    centre_x = (box[0] + box[2]) / 2
    centre_y = (box[1] + box[3]) / 2
    return region[0] <= centre_x <= region[2] and region[1] <= centre_y <= region[3]


def helmet_sits_on_head(person: Detection, helmet: Detection) -> bool:
    """Whether a hardhat box may speak for this worker's head at all.

    Three gates, each answering a way a box can be a hardhat and still not be on that head: it
    is centred outside the head region (on the chest, on the person behind), it is mostly
    outside the head region, or it is the wrong size to be a helmet on a worker of that height.
    """
    person_box = _box(person)
    person_height = max(0.0, person_box[3] - person_box[1])
    if person_height <= 0:
        return False
    box = _box(helmet)
    box_height = max(0.0, box[3] - box[1])
    ratio = box_height / person_height
    if not HELMET_HEIGHT_MIN_RATIO <= ratio <= HELMET_HEIGHT_MAX_RATIO:
        return False
    region = head_region(person)
    if not _centre_inside(box, region):
        return False
    box_area = max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
    if box_area <= 0:
        return False
    return _intersection(box, region) / box_area >= HEAD_REGION_MIN_CONTAINMENT


def _owner(candidate: Detection, people: list[Detection]) -> int | None:
    """The person a PPE box belongs to.

    The conflict resolver already attributes every box to a person index, and that answer is
    used when it exists. When it does not (a caller passing raw detections) the box is
    attributed to the smallest person box containing its centre, which is the same rule the
    measurement script uses, rather than dropping the evidence silently.
    """
    index = getattr(candidate, "person_index", None)
    if isinstance(index, int) and 0 <= index < len(people):
        return index
    centre_x = (float(candidate.x1) + float(candidate.x2)) / 2
    centre_y = (float(candidate.y1) + float(candidate.y2)) / 2
    best: int | None = None
    best_area = 0.0
    for position, person in enumerate(people):
        if not (person.x1 <= centre_x <= person.x2 and person.y1 <= centre_y <= person.y2):
            continue
        area = max(0.0, float(person.x2 - person.x1)) * max(0.0, float(person.y2 - person.y1))
        if best is None or area < best_area:
            best, best_area = position, area
    return best


def _reading(
    index: int,
    person: Detection,
    helmets: list[Detection],
    negatives: list[Detection],
    negative_floor: float,
) -> HeadReading:
    box = (int(person.x1), int(person.y1), int(person.x2), int(person.y2))
    strongest_negative = max(negatives, key=lambda item: item.confidence, default=None)
    if strongest_negative is not None and strongest_negative.confidence >= negative_floor:
        return HeadReading(
            index, NO_HELMET, round(float(strongest_negative.confidence), 4), REASON_NEGATIVE, box
        )
    confident = [
        item
        for item in helmets
        if item.confidence >= HELMET_SURE_CONFIDENCE and helmet_sits_on_head(person, item)
    ]
    if confident:
        best = max(confident, key=lambda item: item.confidence)
        return HeadReading(index, HELMET, round(float(best.confidence), 4), REASON_HELMET, box)
    if helmets:
        best = max(helmets, key=lambda item: item.confidence)
        reason = REASON_WEAK if helmet_sits_on_head(person, best) else REASON_OFF_HEAD
        return HeadReading(index, UNCERTAIN, round(float(best.confidence), 4), reason, box)
    return HeadReading(index, UNCERTAIN, 0.0, REASON_NONE, box)


def assess_heads(
    detections: list[Detection], *, negative_floor: float | None = None
) -> HeadAssessment:
    """One head state per person box in this frame.

    Callers pass detections that already went through ``resolve_ppe_conflicts``, so a head
    carries either the positive or the negative box for its helmet evidence and not both.
    ``negative_floor`` defaults to the product's own alert floor, read at call time so a
    deployment that tuned it keeps one threshold.
    """
    people = [item for item in detections if canonical_class_name(item.class_name) == "Person"]
    if not people:
        return HeadAssessment(())
    floor = negative_floor
    if floor is None:
        from app.core.postprocess import negative_threshold

        floor = negative_threshold()
    helmets: dict[int, list[Detection]] = defaultdict(list)
    negatives: dict[int, list[Detection]] = defaultdict(list)
    for item in detections:
        name = canonical_class_name(item.class_name)
        if name not in ("Hardhat", "NO-Hardhat"):
            continue
        owner = _owner(item, people)
        if owner is None:
            continue
        (helmets if name == "Hardhat" else negatives)[owner].append(item)
    readings = tuple(
        _reading(index, person, helmets.get(index, []), negatives.get(index, []), floor)
        for index, person in enumerate(people)
    )
    return HeadAssessment(readings)


__all__ = [
    "HEAD_STATES",
    "HELMET",
    "HELMET_SURE_CONFIDENCE",
    "NO_HELMET",
    "REASON_LABELS_AR",
    "STATE_LABELS_AR",
    "UNCERTAIN",
    "HeadAssessment",
    "HeadReading",
    "HeadSummary",
    "assess_heads",
    "head_region",
    "helmet_sits_on_head",
    "summarise_tallies",
]
