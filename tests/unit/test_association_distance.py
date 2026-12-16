"""Equipment far from every worker is not attributed to the nearest one.

The historical behaviour is unbounded nearest-person association: every equipment box
belongs to somebody. That mislabels a stray helmet in the corner of the frame as a
person's worn helmet and can silence a real violation. The new setting keeps that
behaviour by default (ratio 0) and only bounds the distance when an operator asks.
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.detector import Detection
from app.core.postprocess import resolve_ppe_conflicts


def det(name, confidence=0.9, box=(20, 10, 60, 40)):
    return Detection(0, name, confidence, *box)


@pytest.fixture
def unbounded(monkeypatch):
    monkeypatch.setattr(settings, "ASSOCIATION_MAX_DISTANCE_RATIO", 0.0)


def _names(final):
    return [d.class_name for d in final]


def test_default_keeps_the_historical_unbounded_association(unbounded):
    """A helmet 500px away from the only person is still that person's helmet."""
    raw = [det("Person", box=(0, 0, 100, 200)), det("Hardhat", box=(600, 10, 660, 40))]

    final = resolve_ppe_conflicts(raw)

    hardhat = next(d for d in final if d.class_name == "Hardhat")
    assert hardhat.person_index == 0


def test_configured_ratio_leaves_distant_equipment_unassigned(monkeypatch):
    monkeypatch.setattr(settings, "ASSOCIATION_MAX_DISTANCE_RATIO", 0.5)
    raw = [det("Person", box=(0, 0, 100, 200)), det("Hardhat", box=(600, 10, 660, 40))]

    final = resolve_ppe_conflicts(raw)

    hardhat = next(d for d in final if d.class_name == "Hardhat")
    assert hardhat.person_index is None


def test_configured_ratio_keeps_nearby_equipment_assigned(monkeypatch):
    monkeypatch.setattr(settings, "ASSOCIATION_MAX_DISTANCE_RATIO", 0.5)
    raw = [det("Person", box=(0, 0, 100, 200)), det("Hardhat", box=(20, 10, 60, 40))]

    final = resolve_ppe_conflicts(raw)

    hardhat = next(d for d in final if d.class_name == "Hardhat")
    assert hardhat.person_index == 0


def test_distance_limit_uses_the_nearer_of_two_people(monkeypatch):
    monkeypatch.setattr(settings, "ASSOCIATION_MAX_DISTANCE_RATIO", 0.5)
    raw = [
        det("Person", box=(0, 0, 100, 200)),
        det("Person", box=(400, 0, 500, 200)),
        det("Hardhat", box=(410, 10, 450, 40)),
    ]

    final = resolve_ppe_conflicts(raw)

    hardhat = next(d for d in final if d.class_name == "Hardhat")
    assert hardhat.person_index == 1


def test_distant_equipment_no_longer_suppresses_a_near_violation(monkeypatch):
    """The point of the setting: a corner helmet cannot mask a worker without one."""
    monkeypatch.setattr(settings, "ASSOCIATION_MAX_DISTANCE_RATIO", 0.5)
    raw = [
        det("Person", box=(0, 0, 100, 200)),
        det("Hardhat", 0.95, box=(600, 10, 660, 40)),
        det("NO-Hardhat", 0.70, box=(10, 10, 50, 40)),
    ]

    final = resolve_ppe_conflicts(raw)

    assert "NO-Hardhat" in _names(final)
    assert "Hardhat" in _names(final)


def test_ratio_must_be_non_negative():
    with pytest.raises(ValueError):
        settings.__class__(_env_file=None, ASSOCIATION_MAX_DISTANCE_RATIO=-0.1)
