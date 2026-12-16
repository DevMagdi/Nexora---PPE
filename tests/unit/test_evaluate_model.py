from __future__ import annotations

from pathlib import Path

import pytest

from scripts.evaluate_model import (
    average_precision,
    iou,
    load_label_file,
    score_predictions,
    summarise,
)


def test_iou_of_identical_and_disjoint_boxes():
    box = (0.0, 0.0, 10.0, 10.0)
    assert iou(box, box) == pytest.approx(1.0)
    assert iou(box, (20.0, 20.0, 30.0, 30.0)) == 0.0
    assert iou(box, (5.0, 0.0, 15.0, 10.0)) == pytest.approx(50.0 / 150.0)


def test_label_file_reads_normalised_boxes_into_pixels(tmp_path: Path):
    label = tmp_path / "frame.txt"
    label.write_text("0 0.5 0.5 0.2 0.4\n2 0.25 0.25 0.5 0.5\n", encoding="utf-8")

    boxes = load_label_file(label, width=100, height=200)

    assert boxes[0][0] == 0
    assert boxes[0][1] == pytest.approx((40.0, 60.0, 60.0, 140.0))
    assert boxes[1][0] == 2
    assert boxes[1][1] == pytest.approx((0.0, 0.0, 50.0, 100.0))


def test_missing_label_file_is_an_empty_list(tmp_path: Path):
    assert load_label_file(tmp_path / "absent.txt", 10, 10) == []


def test_average_precision_of_a_perfect_and_an_empty_run():
    assert average_precision([(0.9, True), (0.8, True)], 2) == pytest.approx(1.0)
    assert average_precision([], 3) == 0.0
    # One hit and one false positive on one ground-truth box: precision 0.5 at recall 1.0.
    assert average_precision([(0.9, True), (0.8, False)], 1) == pytest.approx(1.0)
    # A false positive ranked first costs precision before the hit is found.
    assert average_precision([(0.9, False), (0.8, True)], 1) == pytest.approx(0.5)


def test_score_reports_per_class_precision_recall_and_map():
    ground_truth = {
        "a.jpg": [(0, (0.0, 0.0, 10.0, 10.0)), (0, (50.0, 50.0, 60.0, 60.0))],
        "b.jpg": [(0, (0.0, 0.0, 10.0, 10.0))],
    }
    predictions = [
        # hits both boxes in a.jpg
        {"image": "a.jpg", "class_id": 0, "confidence": 0.9, "box": (0.0, 0.0, 10.0, 10.0)},
        {"image": "a.jpg", "class_id": 0, "confidence": 0.8, "box": (50.0, 50.0, 60.0, 60.0)},
        # misses b.jpg entirely
        {"image": "b.jpg", "class_id": 0, "confidence": 0.7, "box": (90.0, 90.0, 99.0, 99.0)},
    ]

    scored = score_predictions(predictions, ground_truth, {0: "Hardhat"})

    stats = scored["per_class"]["Hardhat"]
    assert stats["ground_truth"] == 3
    assert stats["true_positives"] == 2
    assert stats["false_positives"] == 1
    assert stats["false_negatives"] == 1
    assert stats["precision"] == pytest.approx(2 / 3, abs=1e-4)
    assert stats["recall"] == pytest.approx(2 / 3, abs=1e-4)
    assert 0.6 < stats["ap50"] <= 0.7
    assert scored["map50"] == stats["ap50"]


def test_a_class_without_ground_truth_is_not_scored():
    scored = score_predictions(
        [{"image": "a.jpg", "class_id": 1, "confidence": 0.9, "box": (0.0, 0.0, 5.0, 5.0)}],
        {"a.jpg": [(0, (0.0, 0.0, 10.0, 10.0))]},
        {0: "Hardhat", 1: "Gloves"},
    )

    assert "Gloves" not in scored["per_class"]
    assert scored["map50"] == 0.0


def test_summary_names_the_weakest_classes_in_plain_words():
    scored = {
        "per_class": {
            "Hardhat": {
                "ap50": 0.9,
                "precision": 0.9,
                "recall": 0.9,
                "false_positives": 1,
                "false_negatives": 1,
            },
            "NO-Hardhat": {
                "ap50": 0.2,
                "precision": 0.8,
                "recall": 0.2,
                "false_positives": 1,
                "false_negatives": 8,
            },
            "Gloves": {
                "ap50": 0.3,
                "precision": 0.2,
                "recall": 0.9,
                "false_positives": 12,
                "false_negatives": 1,
            },
        },
        "map50": 0.47,
    }

    lines = summarise(scored)

    assert any("NO-Hardhat" in line and "misses more than half" in line for line in lines)
    assert any("Gloves" in line and "not there" in line for line in lines)
    assert not any(line.startswith("Hardhat:") for line in lines)


def test_summary_without_ground_truth_says_so():
    assert "no accuracy figure" in summarise({"per_class": {}, "map50": 0.0})[0]
