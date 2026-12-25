from __future__ import annotations

from pathlib import Path

import pytest

from app.camera.manager import CameraManager
from app.core.detector import Detection
from app.core.head_state import (
    HEAD_STATES,
    HELMET,
    HELMET_SURE_CONFIDENCE,
    NO_HELMET,
    REASON_HELMET,
    REASON_NEGATIVE,
    REASON_NONE,
    REASON_OFF_HEAD,
    REASON_WEAK,
    UNCERTAIN,
    HeadSummary,
    assess_heads,
    helmet_sits_on_head,
    summarise_tallies,
)


def person(
    *, index: int = 0, x1: int = 100, y1: int = 100, x2: int = 200, y2: int = 400
) -> Detection:
    """A worker box: 100 px wide, 300 px tall, so the head region is the top 66 px."""
    return Detection(8, "Person", 0.93, x1, y1, x2, y2, person_index=index)


def hardhat(
    confidence: float, *, index: int = 0, box: tuple[int, int, int, int] = (120, 105, 170, 145)
):
    return Detection(2, "Hardhat", confidence, *box, person_index=index)


def no_hardhat(
    confidence: float, *, index: int = 0, box: tuple[int, int, int, int] = (120, 105, 170, 145)
):
    return Detection(5, "NO-Hardhat", confidence, *box, person_index=index)


def only_reading(detections):
    assessment = assess_heads(detections, negative_floor=0.60)
    assert len(assessment.readings) == 1
    return assessment.readings[0]


def test_a_covered_head_with_weak_helmet_evidence_is_uncertain_not_helmet():
    """The defect this rule exists for: a cap under a hardhat box is not compliance."""
    reading = only_reading([person(), hardhat(0.62)])
    assert reading.state == UNCERTAIN
    assert reading.reason == REASON_WEAK
    assert reading.is_compliant is False


def test_a_real_helmet_is_still_a_helmet():
    reading = only_reading([person(), hardhat(0.88)])
    assert reading.state == HELMET
    assert reading.reason == REASON_HELMET
    assert reading.is_compliant is True


def test_an_explicit_negative_is_a_violation_not_an_uncertainty():
    reading = only_reading([person(), no_hardhat(0.81)])
    assert reading.state == NO_HELMET
    assert reading.reason == REASON_NEGATIVE


def test_a_worker_with_no_helmet_evidence_at_all_is_uncertain():
    """An unseen item is not an observed violation, and it is certainly not compliance."""
    reading = only_reading([person()])
    assert reading.state == UNCERTAIN
    assert reading.reason == REASON_NONE
    assert reading.confidence == 0.0


def test_a_hardhat_box_on_the_chest_cannot_speak_for_the_head():
    chest = hardhat(0.91, box=(120, 280, 175, 330))
    reading = only_reading([person(), chest])
    assert reading.state == UNCERTAIN
    assert reading.reason == REASON_OFF_HEAD
    assert helmet_sits_on_head(person(), chest) is False


def test_a_hardhat_box_the_size_of_a_torso_cannot_speak_for_the_head():
    oversized = hardhat(0.91, box=(105, 100, 195, 260))
    reading = only_reading([person(), oversized])
    assert reading.state == UNCERTAIN
    assert reading.reason == REASON_OFF_HEAD


def test_explicit_negative_evidence_wins_over_a_helmet_box_on_the_same_head():
    reading = only_reading([person(), hardhat(0.90), no_hardhat(0.61)])
    assert reading.state == NO_HELMET
    assert reading.reason == REASON_NEGATIVE


def test_every_person_gets_its_own_head_state():
    people = [person(index=0), person(index=1, x1=300, x2=400)]
    detections = [
        *people,
        hardhat(0.88, index=0),
        hardhat(0.58, index=1, box=(320, 105, 370, 145)),
    ]
    assessment = assess_heads(detections, negative_floor=0.60)
    assert [reading.state for reading in assessment.readings] == [HELMET, UNCERTAIN]
    assert assessment.counts == {HELMET: 1, NO_HELMET: 0, UNCERTAIN: 1}


def test_a_frame_with_no_worker_has_no_head_states():
    assessment = assess_heads([hardhat(0.9)])
    assert assessment.readings == ()
    assert assessment.summary == HeadSummary()


def test_uncertain_is_never_in_the_compliance_denominator():
    summary = HeadSummary(helmet=6, no_helmet=2, uncertain=5)
    assert summary.counted == 8
    assert summary.total == 13
    assert summary.rate == pytest.approx(0.75)


def test_no_figure_is_invented_when_nothing_could_be_counted():
    """Five unreadable heads are not a 100% compliance rate."""
    summary = HeadSummary(helmet=0, no_helmet=0, uncertain=5)
    assert summary.counted == 0
    assert summary.rate is None
    assert summary.as_dict()["rate"] is None


def test_stored_tallies_add_up_through_one_function():
    summary = summarise_tallies([(6, 2, 5), (2, 0, 0), (0, 0, 4)])
    assert summary == HeadSummary(helmet=8, no_helmet=2, uncertain=9)
    assert summary.counted == 10


def test_the_band_sits_above_the_display_floor_and_below_certainty():
    from app.core.config import settings

    assert settings.DETECTION_CONFIDENCE < HELMET_SURE_CONFIDENCE < 1.0
    assert settings.DETECTION_NEGATIVE_CONFIDENCE <= HELMET_SURE_CONFIDENCE


def test_live_counts_carry_head_states_without_changing_the_box_counts():
    """The live counters say what the model drew and what it could judge, separately."""
    detections = [
        person(),
        person(index=1, x1=300, x2=400),
        hardhat(0.88),
        hardhat(0.62, index=1, box=(320, 105, 370, 145)),
    ]
    counts = CameraManager._compute_counts(detections)
    before = dict(counts)
    CameraManager._merge_head_counts(counts, assess_heads(detections, negative_floor=0.60))
    assert counts["hardhat"] == before["hardhat"] == 2
    assert counts["total"] == before["total"]
    assert counts["head_helmet"] == 1
    assert counts["head_uncertain"] == 1
    assert counts["head_no_helmet"] == 0
    assert set(HEAD_STATES) == {"helmet", "no_helmet", "uncertain"}


def test_the_head_state_migration_only_adds_a_table():
    """Existing rows keep their meaning: the migration creates and alters nothing else."""
    source = Path("migrations/versions/20261232_head_state_tallies.py").read_text()
    upgrade = source.split("def upgrade()")[1].split("def downgrade()")[0]
    assert "create_table" in upgrade
    for forbidden in ("alter_column", "drop_table", "drop_column", "execute("):
        assert forbidden not in upgrade


class _FakeResult:
    def scalar_one_or_none(self):
        return None


class _FakeSession:
    """Enough of a session to see what a camera would write, without a database."""

    def __init__(self) -> None:
        self.added: list = []
        self.commits = 0

    async def execute(self, *_args, **_kwargs):
        return _FakeResult()

    def add(self, row) -> None:
        self.added.append(row)

    async def commit(self) -> None:
        self.commits += 1

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


async def test_a_camera_writes_one_head_state_sample_a_minute(monkeypatch):
    """The tally is sampled, not per frame: a five-frame-a-second camera writes one a minute."""
    from app.camera.manager import CameraManager, _CameraEntry
    from app.db import session as session_module

    sessions: list[_FakeSession] = []

    def factory():
        session = _FakeSession()
        sessions.append(session)
        return session

    monkeypatch.setattr(session_module, "AsyncSessionLocal", factory)
    manager = CameraManager.__new__(CameraManager)
    entry = _CameraEntry(camera_id=7, source=None, enabled_classes=["helmet"])
    heads = assess_heads(
        [
            person(),
            hardhat(0.62),
            person(index=1, x1=300, x2=400),
            hardhat(0.90, index=1, box=(320, 105, 370, 145)),
        ],
        negative_floor=0.60,
    )

    await manager._record_head_states(entry, heads)
    assert len(sessions) == 1
    row = sessions[0].added[0]
    assert (row.helmet, row.no_helmet, row.uncertain) == (1, 0, 1)
    assert sessions[0].commits == 1

    await manager._record_head_states(entry, heads)
    assert len(sessions) == 1, "a second frame in the same minute must not write again"


async def test_a_camera_whose_helmet_rule_is_off_writes_no_head_states(monkeypatch):
    from app.camera.manager import CameraManager, _CameraEntry
    from app.db import session as session_module

    sessions: list[_FakeSession] = []

    def factory():
        session = _FakeSession()
        sessions.append(session)
        return session

    monkeypatch.setattr(session_module, "AsyncSessionLocal", factory)
    manager = CameraManager.__new__(CameraManager)
    entry = _CameraEntry(camera_id=8, source=None, enabled_classes=["vest"])
    await manager._record_head_states(
        entry, assess_heads([person(), hardhat(0.62)], negative_floor=0.60)
    )
    assert sessions == []
