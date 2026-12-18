from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts.measure_accuracy import (
    EXCLUDED_DATASET_CLASSES,
    average_precision,
    box_iou,
    dataset_fingerprint,
    height_band,
    load_split,
    match_detections,
    read_dataset_yaml,
    wilson_interval,
)


def box(x1: float, y1: float, x2: float, y2: float) -> list[float]:
    return [x1, y1, x2, y2]


def test_box_iou_of_identical_disjoint_and_partial_boxes():
    square = (0.0, 0.0, 10.0, 10.0)
    assert box_iou(square, square) == pytest.approx(1.0)
    assert box_iou(square, (20.0, 20.0, 30.0, 30.0)) == 0.0
    assert box_iou(square, (5.0, 0.0, 15.0, 10.0)) == pytest.approx(50.0 / 150.0)


def test_matching_uses_each_ground_truth_box_once():
    ground_truth = [{"class": "Hardhat", "box": box(0, 0, 10, 10)}]
    detections = [
        {"class": "Hardhat", "confidence": 0.9, "box": box(0, 0, 10, 10)},
        {"class": "Hardhat", "confidence": 0.8, "box": box(0, 0, 10, 10)},
    ]

    matches = match_detections(detections, ground_truth, 0.5)

    assert matches == [(0, 0)]


def test_matching_prefers_the_higher_confidence_detection():
    ground_truth = [{"class": "Person", "box": box(0, 0, 100, 100)}]
    detections = [
        {"class": "Person", "confidence": 0.4, "box": box(0, 0, 100, 100)},
        {"class": "Person", "confidence": 0.7, "box": box(0, 0, 100, 100)},
    ]

    matches = match_detections(detections, ground_truth, 0.5)

    assert matches == [(1, 0)]


def test_matching_rejects_a_box_below_the_iou_threshold():
    ground_truth = [{"class": "Person", "box": box(0, 0, 100, 100)}]
    detections = [{"class": "Person", "confidence": 0.9, "box": box(0, 0, 100, 10)}]

    assert match_detections(detections, ground_truth, 0.5) == []


def test_average_precision_of_a_perfect_run_is_one():
    assert average_precision([(0.9, True), (0.8, True)], 2) == pytest.approx(1.0)


def test_average_precision_of_no_detections_or_no_ground_truth_is_zero():
    assert average_precision([], 5) == 0.0
    assert average_precision([(0.9, True)], 0) == 0.0


def test_average_precision_counts_a_false_positive_before_the_true_positive():
    perfect = average_precision([(0.9, True)], 1)
    with_noise = average_precision([(0.9, False), (0.8, True)], 1)

    assert perfect == pytest.approx(1.0)
    assert with_noise < perfect


def test_height_band_boundaries_are_upper_bound_exclusive():
    assert height_band(39.9) == "under_40_px"
    assert height_band(40) == "40_to_80_px"
    assert height_band(79.9) == "40_to_80_px"
    assert height_band(80) == "80_to_150_px"
    assert height_band(149.9) == "80_to_150_px"
    assert height_band(150) == "150_px_and_above"
    assert height_band(5000) == "150_px_and_above"


def test_wilson_interval_brackets_the_observed_rate_and_needs_a_denominator():
    low, high = wilson_interval(9, 24)
    assert low < 9 / 24 < high
    assert 0.0 <= low <= high <= 1.0
    assert wilson_interval(0, 0) is None


def test_wilson_interval_widens_as_the_denominator_shrinks():
    narrow = wilson_interval(50, 100)
    wide = wilson_interval(5, 10)

    assert (narrow[1] - narrow[0]) < (wide[1] - wide[0])


def test_dataset_yaml_names_are_read_as_the_authority(tmp_path: Path):
    (tmp_path / "data.yaml").write_text(
        "names:\n- helmet\n- no-helmet\n- person\nnc: 3\n"
        "roboflow:\n  license: CC BY 4.0\n  project: example\n",
        encoding="utf-8",
    )

    names, document = read_dataset_yaml(tmp_path / "data.yaml")

    assert names == {0: "helmet", 1: "no-helmet", 2: "person"}
    assert document["roboflow"]["license"] == "CC BY 4.0"


def test_a_dataset_class_that_is_neither_mapped_nor_excluded_aborts(tmp_path: Path):
    split = tmp_path / "test"
    (split / "images").mkdir(parents=True)
    (split / "labels").mkdir(parents=True)
    (split / "images" / "frame.jpg").write_bytes(b"")
    (split / "labels" / "frame.txt").write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
    names = {0: "unheard-of-thing"}

    with pytest.raises(SystemExit):
        load_split(split, names)


def test_mapped_and_excluded_classes_are_counted_separately(tmp_path: Path):
    split = tmp_path / "test"
    (split / "images").mkdir(parents=True)
    (split / "labels").mkdir(parents=True)
    (split / "images" / "frame.jpg").write_bytes(b"")
    (split / "labels" / "frame.txt").write_text(
        "0 0.5 0.5 0.2 0.2\n1 0.5 0.5 0.1 0.1\n", encoding="utf-8"
    )
    names = {0: "person", 1: "excavator"}
    assert "excavator" in EXCLUDED_DATASET_CLASSES

    _, _, used, skipped, problems = load_split(split, names)

    assert used == {"Person": 1}
    assert skipped == {"excavator": 1}
    assert problems == []


def test_excluded_images_leave_the_split_and_the_fingerprint_changes(tmp_path: Path):
    split = tmp_path / "test"
    (split / "images").mkdir(parents=True)
    (split / "labels").mkdir(parents=True)
    for stem in ("first", "second"):
        (split / "images" / f"{stem}.jpg").write_bytes(stem.encode())
        (split / "labels" / f"{stem}.txt").write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
    names = {0: "person"}

    all_images, all_labels, _, _, _ = load_split(split, names)
    kept_images, kept_labels, _, _, _ = load_split(split, names, {"second"})

    assert [path.stem for path in all_images] == ["first", "second"]
    assert [path.stem for path in kept_images] == ["first"]
    assert dataset_fingerprint(all_images, all_labels) != dataset_fingerprint(
        kept_images, kept_labels
    )


# Drift guards. The document, the dvr.py comment and the JSON artifacts repeat each other
# on purpose, because a reader should not have to open a 500-line JSON to get a headline
# number. Repeating a number is how it drifts, so these tests tie the prose back to the
# artifact that produced it.

REPO_ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_DIR = REPO_ROOT / "docs" / "accuracy"
DOCUMENT = REPO_ROOT / "docs" / "ACCURACY.md"


def load_artifact(name: str) -> dict:
    return json.loads((ARTIFACT_DIR / name).read_text(encoding="utf-8"))


def table_row(*cells: str) -> str:
    """Build the exact Markdown row the document must contain.

    Asserting that a number appears somewhere in the file is too weak: the same value is
    often repeated in the prose, so a hand edit of one of the two copies would slip
    through. Building the row ties the test to the table cell that carries it.
    """
    return "| " + " | ".join(cells) + " |"


def test_the_document_quotes_every_headline_number_in_the_artifact_tables():
    document = DOCUMENT.read_text(encoding="utf-8")
    gsnvb = load_artifact("gsnvb-v1-test-metrics.json")
    mAP50 = gsnvb["overall"]["mAP50_at_product_threshold"]

    assert f"mAP50 over those five classes is {mAP50:.4f}" in document

    # The stated mean is the mean of the stated rows, to four places.
    mean = sum(values["ap50_all_detections"] for values in gsnvb["per_class"].values()) / len(
        gsnvb["per_class"]
    )
    assert round(mean, 4) == gsnvb["overall"]["mAP50_all_detections"]

    for name, values in gsnvb["per_class"].items():
        low, high = values["recall_at_threshold_ci95"]
        # Every class states its own AP50, Person included: the mAP quoted beside the
        # table is the mean of these rows, so a reader can recompute it.
        ap = f"{values['ap50_all_detections']:.4f}"
        row = table_row(
            name,
            str(values["ground_truth_boxes"]),
            str(values["true_positives"]),
            f"{values['recall_at_threshold']:.4f}",
            f"{low:.4f} to {high:.4f}",
            ap,
        )
        assert row in document, row

    helmet = gsnvb["negative_classes_at_alert_threshold"]["NO-Hardhat"]
    gt = helmet["ground_truth_boxes"]
    hit = helmet["detected_at_negative_threshold"]
    low, high = helmet["recall_at_negative_threshold_ci95"]
    rate = helmet["recall_at_negative_threshold"]
    for label in (
        "Detected at the 0.60 alert floor",
        "Detected at the 0.60 floor after the conflict resolver",
    ):
        assert (
            table_row(label, f"{hit} of {gt}", f"{rate:.4f}", f"{low:.4f} to {high:.4f}")
            in document
        )

    display = gsnvb["per_class"]["NO-Hardhat"]
    display_low, display_high = display["recall_at_threshold_ci95"]
    assert (
        table_row(
            "Detected at the 0.50 display threshold",
            f"{display['true_positives']} of {display['ground_truth_boxes']}",
            f"{display['recall_at_threshold']:.4f}",
            f"{display_low:.4f} to {display_high:.4f}",
        )
        in document
    )

    missed = gt - hit
    assert (
        table_row(
            "Missed at the alert floor",
            f"{missed} of {gt}",
            f"{missed / gt:.4f}",
            f"{1 - high:.4f} to {1 - low:.4f}",
        )
        in document
    )

    for name in ("NO-Safety Vest", "NO-Hardhat"):
        values = gsnvb["negative_classes_at_alert_threshold"][name]
        band_low, band_high = values["recall_at_negative_threshold_ci95"]
        assert (
            table_row(
                name,
                f"{values['detected_at_negative_threshold']} of {values['ground_truth_boxes']}",
                f"{values['recall_at_negative_threshold']:.4f}",
                f"{band_low:.4f} to {band_high:.4f}",
            )
            in document
        )


def test_the_document_quotes_the_size_bands_and_every_artifact_hash():
    document = DOCUMENT.read_text(encoding="utf-8")
    v30 = load_artifact("construction-site-safety-v30-test-metrics.json")
    labels = {
        "150_px_and_above": "150 px and above",
        "80_to_150_px": "80 to 150 px",
        "40_to_80_px": "40 to 80 px",
        "under_40_px": "under 40 px",
    }

    for band in v30["person_recall_by_size"]["bands"]:
        low, high = band["recall_ci95"]
        row = table_row(
            labels[band["band"]],
            str(band["ground_truth_boxes"]),
            str(band["detected"]),
            f"{band['recall']:.4f}",
            f"{low:.4f} to {high:.4f}",
        )
        assert row in document, row

    for path in sorted(ARTIFACT_DIR.glob("*.json")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest in document, path.name


def test_the_dvr_comment_counts_come_from_the_v30_artifact():
    # The docstring is wrapped, so compare on collapsed whitespace.
    source = " ".join((REPO_ROOT / "app" / "camera" / "dvr.py").read_text(encoding="utf-8").split())
    v30 = load_artifact("construction-site-safety-v30-test-metrics.json")
    bands = {band["band"]: band for band in v30["person_recall_by_size"]["bands"]}

    big = bands["150_px_and_above"]
    assert f"{big['detected']} of {big['ground_truth_boxes']}" in source
    small = [bands[name] for name in ("80_to_150_px", "40_to_80_px", "under_40_px")]
    below_total = sum(band["ground_truth_boxes"] for band in small)
    below_hits = sum(band["detected"] for band in small)
    assert f"{below_hits} of the {below_total}" in source
    for band in small[:2]:
        assert f"{band['detected']} of {band['ground_truth_boxes']}" in source


def test_the_excluded_variant_states_what_it_removed():
    variant = load_artifact("gsnvb-v1-test-metrics-excluding-ppe_0014.json")
    excluded = variant["dataset"]["images_excluded"]

    assert variant["dataset"]["images_scored"] == 89
    assert len(excluded) == 1
    assert excluded[0]["image"].startswith("ppe_0014")
    assert excluded[0]["ground_truth_boxes_by_class"] == {"no-helmet": 5, "person": 5}
    assert excluded[0]["image"] in DOCUMENT.read_text(encoding="utf-8")
