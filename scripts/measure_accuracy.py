"""Measure the approved PPE checkpoint on a labelled dataset and store the numbers.

Why this file exists: the only accuracy figures this project had lived in a commit
message, and the recall-versus-person-size figures lived in a comment. Neither could be
checked, re-run or dated, so neither could be said to a client. This script produces the
stored artifact instead: one JSON file whose every number is a count over a stated
denominator, written by a script anyone can run again on the same data.

What it measures, in the order the artifact reports it:

* per-class AP@0.50 and mAP@0.50, twice - once over all detections (the usual
  definition) and once with the product's own display threshold as the confidence floor,
  because a thresholded AP is not the same number as an unthresholded one;
* per-class precision and recall at the product threshold, each with the ground-truth
  box count it was divided by;
* recall of the negative classes at ``DETECTION_NEGATIVE_CONFIDENCE``, the floor the
  alert rule actually requires, before and after the product's own conflict resolver;
* recall of ``Person`` as a function of the person box's pixel height, so the
  recall-versus-distance claim in ``app/camera/dvr.py`` becomes a curve with a
  denominator instead of three numbers in a comment.

What it does not do: it does not train, download weights, or pick a dataset. The
weights must already be on disk and the dataset must already be extracted, because a
number is only worth storing if the bytes behind it can be identified. The dataset's
own ``data.yaml`` is the authority for class names; the class map to the model's
vocabulary is stated here and the run refuses to score a dataset whose classes are
neither mapped nor explicitly excluded.

Method, so a reviewer can judge the number: detections come from the same ultralytics
call the product makes (``app/core/detector.py``, image size 640, NMS IoU 0.7, CPU),
collected at a 0.001 confidence floor so the precision-recall curve is not truncated;
matching is greedy per class in descending confidence at IoU 0.50 with each ground-truth
box used at most once; AP is 101-point interpolated; mAP is the mean over the classes
that have ground truth.

Usage:
    python scripts/measure_accuracy.py \
        --dataset /data/construction-safety-gsnvb --split test \
        --weights Model/ppe.pt --json-out docs/accuracy/gsnvb-v1-metrics.json

The JSON carries no timestamp on purpose: the same weights and the same dataset must
produce the same bytes, so three runs can be compared byte for byte.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

ARTIFACT_KIND = "ppe-detection-accuracy"
ARTIFACT_VERSION = 1

# The dataset's class name -> the model class it is scored as. Read against the
# dataset's own data.yaml on every run: a class that is neither mapped here nor listed
# in EXCLUDED_DATASET_CLASSES aborts the run, so a relabelled export cannot silently
# produce a confident wrong number.
# Keyed by the dataset's own lowercased class name. Two exports of the same subject
# spell the same class differently (``helmet`` and ``Hardhat``), so the table carries the
# spellings that have actually been scored and nothing else; a new spelling aborts.
DATASET_TO_MODEL_CLASS = {
    "person": "Person",
    "helmet": "Hardhat",
    "hardhat": "Hardhat",
    "no-helmet": "NO-Hardhat",
    "no-hardhat": "NO-Hardhat",
    "vest": "Safety Vest",
    "safety vest": "Safety Vest",
    "no-vest": "NO-Safety Vest",
    "no-safety vest": "NO-Safety Vest",
}

# Dataset classes deliberately not scored, with the reason. Ground-truth boxes in these
# classes are counted and reported, never dropped silently.
EXCLUDED_DATASET_CLASSES = {
    "gloves": "no matching model class in the approved checkpoint's industrial vocabulary is scored here",
    "mask": "the product ignores mask classes at display and rule level",
    "no-mask": "the product ignores mask classes at display and rule level",
    "excavator": "not a PPE class",
    "ladder": "not a PPE class",
    "safety cone": "not a PPE class",
    "machinery": "not a PPE class",
    "fire hydrant": "not a PPE class",
    "suv": "not a PPE class",
    "bus": "not a PPE class",
    "dump truck": "not a PPE class",
    "mini-van": "not a PPE class",
    "sedan": "not a PPE class",
    "semi": "not a PPE class",
    "trailer": "not a PPE class",
    "truck and trailer": "not a PPE class",
    "truck": "not a PPE class",
    "van": "not a PPE class",
    "vehicle": "not a PPE class",
    "wheel loader": "not a PPE class",
}

# Person box height in pixels, in the frame the model was given. Upper bound exclusive.
SIZE_BANDS: tuple[tuple[str, int, float], ...] = (
    ("under_40_px", 0, 40),
    ("40_to_80_px", 40, 80),
    ("80_to_150_px", 80, 150),
    ("150_px_and_above", 150, math.inf),
)

# Datasets whose licence and citation are known, keyed by the export's own project name.
# The licence itself always comes from the export's data.yaml; this table adds the credit
# the licence requires, and a run against an unknown project still records whatever the
# export states rather than inventing anything.
DATASET_NOTES = {
    "construction-safety-gsnvb": {
        "title": "construction safety (Roboflow 100, GSNVB)",
        "citation": (
            "Ciaglia, F., Zuppichini, F. S., Guerrie, P., McQuade, M., Solawetz, J. "
            "(2022). Roboflow 100: A Rich, Multi-Domain Object Detection Benchmark. "
            "arXiv:2211.13523."
        ),
        "licence_url": "https://creativecommons.org/licenses/by/4.0/",
    },
    "construction-site-safety": {
        "title": "Construction Site Safety v30 (Roboflow Universe)",
        "citation": "",
        "licence_url": "https://creativecommons.org/licenses/by/4.0/",
    },
}

DETECTION_CONFIDENCE_FLOOR = 0.001
IMAGE_SIZE = 640
NMS_IOU = 0.7
AP_POINTS = 101


def box_iou(
    first: tuple[float, float, float, float], second: tuple[float, float, float, float]
) -> float:
    """Intersection over union of two xyxy boxes."""
    ix1, iy1 = max(first[0], second[0]), max(first[1], second[1])
    ix2, iy2 = min(first[2], second[2]), min(first[3], second[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    intersection = (ix2 - ix1) * (iy2 - iy1)
    first_area = max(0.0, first[2] - first[0]) * max(0.0, first[3] - first[1])
    second_area = max(0.0, second[2] - second[0]) * max(0.0, second[3] - second[1])
    union = first_area + second_area - intersection
    return intersection / union if union > 0 else 0.0


def match_detections(
    detections: list[dict[str, Any]], ground_truth: list[dict[str, Any]], iou_threshold: float
) -> list[tuple[int, int]]:
    """Greedy per-image matching: highest confidence first, best unused box wins.

    Returns ``(detection_index, ground_truth_index)`` pairs for the matches that clear
    ``iou_threshold``. Each ground-truth box is used at most once, which is what keeps
    two overlapping detections from both counting as correct for one labelled box.
    """
    order = sorted(
        range(len(detections)), key=lambda index: (-detections[index]["confidence"], index)
    )
    taken: set[int] = set()
    matches: list[tuple[int, int]] = []
    for detection_index in order:
        best_index, best_iou = -1, 0.0
        for ground_truth_index, box in enumerate(ground_truth):
            if ground_truth_index in taken:
                continue
            value = box_iou(detections[detection_index]["box"], box["box"])
            if value > best_iou:
                best_index, best_iou = ground_truth_index, value
        if best_index >= 0 and best_iou >= iou_threshold:
            taken.add(best_index)
            matches.append((detection_index, best_index))
    return matches


def average_precision(matches: list[tuple[float, bool]], ground_truth_count: int) -> float:
    """101-point interpolated AP from confidence-ordered (confidence, is_true_positive)."""
    if ground_truth_count == 0 or not matches:
        return 0.0
    ordered = sorted(matches, key=lambda pair: -pair[0])
    true_positive = np.cumsum([1 if is_tp else 0 for _, is_tp in ordered]).astype(float)
    false_positive = np.cumsum([0 if is_tp else 1 for _, is_tp in ordered]).astype(float)
    recall = true_positive / ground_truth_count
    precision = true_positive / np.maximum(true_positive + false_positive, 1e-9)
    total = 0.0
    for point in np.linspace(0.0, 1.0, AP_POINTS):
        above = recall >= point
        total += (float(precision[above].max()) if bool(above.any()) else 0.0) / AP_POINTS
    return float(total)


def wilson_interval(successes: int, total: int, z: float = 1.96) -> list[float] | None:
    """95% Wilson score interval for a proportion, or None when there is no denominator."""
    if total <= 0:
        return None
    phat = successes / total
    denominator = 1 + z * z / total
    centre = (phat + z * z / (2 * total)) / denominator
    spread = z * math.sqrt(phat * (1 - phat) / total + z * z / (4 * total * total)) / denominator
    return [round(max(0.0, centre - spread), 4), round(min(1.0, centre + spread), 4)]


def height_band(height: float) -> str:
    """Name the size band a person box height falls in."""
    for name, low, high in SIZE_BANDS:
        if low <= height < high:
            return name
    return SIZE_BANDS[-1][0]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dataset_fingerprint(images: list[Path], labels: list[Path]) -> str:
    """One hash over the file names and bytes of everything scored.

    Paths are relative to the split directory so the same data in two checkouts hashes
    the same. Sorted, so the digest does not depend on directory order.
    """
    digest = hashlib.sha256()
    for root, files in (("images", images), ("labels", labels)):
        for path in sorted(files, key=lambda item: item.name):
            digest.update(f"{root}/{path.name} {sha256_file(path)}\n".encode())
    return digest.hexdigest()


def read_dataset_yaml(path: Path) -> tuple[dict[int, str], dict[str, Any]]:
    """Read class names and the roboflow block from a Roboflow/ultralytics data.yaml.

    The export writes ``names`` as a list (this is the only shape the datasets used here
    come in); a mapping is accepted too so a hand-written yaml still works.
    """
    import yaml

    document = yaml.safe_load(path.read_text())
    raw_names = document.get("names")
    if isinstance(raw_names, list):
        names = {index: str(name) for index, name in enumerate(raw_names)}
    elif isinstance(raw_names, dict):
        names = {int(key): str(value) for key, value in raw_names.items()}
    else:
        raise SystemExit(f"{path} has no usable 'names' block")
    return names, document


def load_split(
    split_dir: Path, names: dict[int, str], exclude_stems: set[str] | None = None
) -> tuple[list[Path], list[Path], Counter, Counter, list[str]]:
    """Collect image/label pairs and count the boxes that will and will not be scored."""
    images = sorted(split_dir.joinpath("images").glob("*.jpg"))
    if not images:
        images = sorted(
            path
            for path in split_dir.joinpath("images").iterdir()
            if path.suffix.lower() in {".jpg", ".jpeg", ".png"}
        )
    if exclude_stems:
        images = [image for image in images if image.stem not in exclude_stems]
    labels = [split_dir.joinpath("labels", image.stem + ".txt") for image in images]
    used: Counter = Counter()
    skipped: Counter = Counter()
    problems: list[str] = []
    for image, label in zip(images, labels, strict=True):
        if not label.is_file():
            problems.append(f"no label file for {image.name}")
            continue
        for line in label.read_text().splitlines():
            parts = line.split()
            if not parts:
                continue
            if len(parts) != 5:
                problems.append(f"{label.name}: line with {len(parts)} fields")
                continue
            class_id = int(float(parts[0]))
            name = names.get(class_id)
            if name is None:
                problems.append(f"{label.name}: class id {class_id} is not in data.yaml")
                continue
            model_class = DATASET_TO_MODEL_CLASS.get(name.strip().lower())
            if model_class is None:
                if name.strip().lower() not in EXCLUDED_DATASET_CLASSES:
                    raise SystemExit(
                        f"Dataset class {name!r} is neither mapped to a model class nor listed as "
                        "excluded. State the mapping in DATASET_TO_MODEL_CLASS before scoring."
                    )
                skipped[name] += 1
            else:
                used[model_class] += 1
    return images, labels, used, skipped, problems


def collect_predictions(
    images: list[Path], names: dict[int, str], weights: Path
) -> tuple[list[dict[str, Any]], list[str]]:
    """Run the product's inference call once per image and keep every detection.

    ``conf`` is the artifact's confidence floor, not the product threshold: the whole
    point is to see the curve, then threshold it in the report.
    """
    from ultralytics import YOLO

    model = YOLO(str(weights), task="detect")
    model_names = {int(key): str(value) for key, value in model.names.items()}
    for name in names.values():
        expected = DATASET_TO_MODEL_CLASS.get(name.strip().lower())
        if expected is None:
            continue
        if expected not in model_names.values():
            raise SystemExit(
                f"The checkpoint has no class {expected!r}, which the dataset calls {name!r}. "
                "Refusing to score a class the model cannot name."
            )
    records: list[dict[str, Any]] = []
    for image in images:
        result = model(
            str(image),
            conf=DETECTION_CONFIDENCE_FLOOR,
            iou=NMS_IOU,
            imgsz=IMAGE_SIZE,
            verbose=False,
        )[0]
        boxes = result.boxes
        detections = []
        if boxes is not None:
            for box in boxes:
                confidence = float(box.conf[0])
                coords = [float(value) for value in box.xyxy[0]]
                if not all(math.isfinite(value) for value in (confidence, *coords)):
                    continue
                detections.append(
                    {
                        "class": model_names[int(box.cls[0])],
                        "confidence": confidence,
                        "box": coords,
                    }
                )
        height, width = result.orig_shape[0], result.orig_shape[1]
        records.append(
            {
                "image": image.name,
                "width": int(width),
                "height": int(height),
                "detections": detections,
            }
        )
    return records, sorted(set(model_names.values()))


def build_ground_truth(
    images: list[Path], labels: list[Path], names: dict[int, str]
) -> list[dict[str, Any]]:
    """Ground-truth boxes in pixel space, tagged with the model class and box height."""
    from PIL import Image

    records: list[dict[str, Any]] = []
    for image, label in zip(images, labels, strict=True):
        with Image.open(image) as handle:
            width, height = handle.size
        boxes: list[dict[str, Any]] = []
        for line in label.read_text().splitlines():
            parts = line.split()
            if len(parts) != 5:
                continue
            name = names.get(int(float(parts[0])))
            if name is None:
                continue
            model_class = DATASET_TO_MODEL_CLASS.get(name.strip().lower())
            if model_class is None:
                continue
            cx, cy, box_width, box_height = (float(value) for value in parts[1:])
            boxes.append(
                {
                    "class": model_class,
                    "dataset_class": name,
                    "box": [
                        (cx - box_width / 2) * width,
                        (cy - box_height / 2) * height,
                        (cx + box_width / 2) * width,
                        (cy + box_height / 2) * height,
                    ],
                    "height_px": box_height * height,
                }
            )
        records.append({"image": image.name, "width": width, "height": height, "boxes": boxes})
    return records


def score(
    ground_truth: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    model_classes: Iterable[str],
    confidence: float,
    negative_confidence: float,
    match_iou: float,
) -> dict[str, Any]:
    """Per-class AP and thresholded precision/recall, with every denominator stated."""
    model_classes = list(model_classes)
    predictions_by_image = {record["image"]: record for record in predictions}
    gt_count = Counter()
    for record in ground_truth:
        for box in record["boxes"]:
            gt_count[box["class"]] += 1

    per_class: dict[str, Any] = {}
    for class_name in model_classes:
        if gt_count[class_name] == 0:
            continue
        curve: list[tuple[float, bool]] = []
        curve_at_floor: list[tuple[float, bool]] = []
        tp = fp = 0
        for record in ground_truth:
            boxes = [box for box in record["boxes"] if box["class"] == class_name]
            image_predictions = predictions_by_image.get(record["image"], {"detections": []})
            detections = [
                det for det in image_predictions["detections"] if det["class"] == class_name
            ]
            matches = match_detections(detections, boxes, match_iou)
            matched_detections = {index for index, _ in matches}
            for index, detection in enumerate(detections):
                curve.append((detection["confidence"], index in matched_detections))
                if detection["confidence"] >= confidence:
                    curve_at_floor.append((detection["confidence"], index in matched_detections))
                    if index in matched_detections:
                        tp += 1
                    else:
                        fp += 1
        fn = gt_count[class_name] - tp
        confidences = [value for value, _ in curve]
        at_quarter = [is_tp for value, is_tp in curve if value >= 0.25]
        per_class[class_name] = {
            "ground_truth_boxes": gt_count[class_name],
            "ap50_all_detections": round(average_precision(curve, gt_count[class_name]), 4),
            "ap50_at_product_threshold": round(
                average_precision(curve_at_floor, gt_count[class_name]), 4
            ),
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "precision_at_threshold": round(tp / (tp + fp), 4) if tp + fp else None,
            "recall_at_threshold": round(tp / gt_count[class_name], 4),
            "recall_at_threshold_ci95": wilson_interval(tp, gt_count[class_name]),
            "detections_at_threshold": tp + fp,
            "detections_at_0_25": len(at_quarter),
            "detections_at_0_25_true_positives": sum(1 for is_tp in at_quarter if is_tp),
            "max_confidence": round(max(confidences), 4) if confidences else None,
            "detections_collected": len(confidences),
        }

    scored = {name: value for name, value in per_class.items() if value["ground_truth_boxes"]}
    return {
        "classes_scored": sorted(scored),
        "mAP50_all_detections": round(
            sum(value["ap50_all_detections"] for value in scored.values()) / len(scored), 4
        ),
        "mAP50_at_product_threshold": round(
            sum(value["ap50_at_product_threshold"] for value in scored.values()) / len(scored), 4
        ),
        "per_class": {name: per_class[name] for name in sorted(per_class)},
    }


def negative_recall(
    ground_truth: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    negative_classes: list[str],
    negative_confidence: float,
    match_iou: float,
) -> dict[str, Any]:
    """Recall of each negative class at the floor the alert rule requires."""
    predictions_by_image = {record["image"]: record for record in predictions}
    result: dict[str, Any] = {}
    for class_name in negative_classes:
        gt_total = tp = 0
        for record in ground_truth:
            boxes = [box for box in record["boxes"] if box["class"] == class_name]
            if not boxes:
                continue
            gt_total += len(boxes)
            detections = [
                det
                for det in predictions_by_image.get(record["image"], {"detections": []})[
                    "detections"
                ]
                if det["class"] == class_name and det["confidence"] >= negative_confidence
            ]
            tp += len(match_detections(detections, boxes, match_iou))
        if gt_total == 0:
            continue
        result[class_name] = {
            "ground_truth_boxes": gt_total,
            "detected_at_negative_threshold": tp,
            "recall_at_negative_threshold": round(tp / gt_total, 4),
            "recall_at_negative_threshold_ci95": wilson_interval(tp, gt_total),
            "confidence_floor": negative_confidence,
        }
    return result


def resolved_negative_recall(
    ground_truth: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    negative_classes: list[str],
    confidence: float,
    match_iou: float,
) -> dict[str, Any]:
    """Negative recall after the product's own conflict resolver has run.

    This is the number the alert path sees: the resolver drops a negative box that loses
    to a positive box for the same person and rule, and applies the negative confidence
    floor itself, so recall here can only be at or below the raw number.
    """
    from app.core.detector import Detection
    from app.core.postprocess import resolve_ppe_conflicts

    predictions_by_image = {record["image"]: record for record in predictions}
    result: dict[str, Any] = {}
    for class_name in negative_classes:
        gt_total = tp = 0
        for record in ground_truth:
            boxes = [box for box in record["boxes"] if box["class"] == class_name]
            if not boxes:
                continue
            gt_total += len(boxes)
            raw = predictions_by_image.get(record["image"], {"detections": []})["detections"]
            detections = [
                Detection(
                    class_id=-1,
                    class_name=det["class"],
                    confidence=det["confidence"],
                    x1=int(det["box"][0]),
                    y1=int(det["box"][1]),
                    x2=int(det["box"][2]),
                    y2=int(det["box"][3]),
                )
                for det in raw
                if det["confidence"] >= confidence
            ]
            kept = resolve_ppe_conflicts(detections, display_confidence=confidence)
            survivors = [
                {
                    "class": det.class_name,
                    "confidence": det.confidence,
                    "box": [det.x1, det.y1, det.x2, det.y2],
                }
                for det in kept
                if det.class_name == class_name
            ]
            tp += len(match_detections(survivors, boxes, match_iou))
        if gt_total == 0:
            continue
        result[class_name] = {
            "ground_truth_boxes": gt_total,
            "detected_after_resolution": tp,
            "recall_after_resolution": round(tp / gt_total, 4),
            "recall_after_resolution_ci95": wilson_interval(tp, gt_total),
        }
    return result


def person_size_bands(
    ground_truth: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    confidence: float,
    match_iou: float,
) -> dict[str, Any]:
    """Recall of Person as a function of the person box's pixel height.

    Each labelled person box lands in exactly one band, and it counts as found only if a
    Person detection at the product threshold matches it at the match IoU. The band
    counts are the denominators, so the bands cannot be quoted without them.
    """
    predictions_by_image = {record["image"]: record for record in predictions}
    totals: Counter = Counter()
    found: Counter = Counter()
    for record in ground_truth:
        boxes = [box for box in record["boxes"] if box["class"] == "Person"]
        if not boxes:
            continue
        detections = [
            det
            for det in predictions_by_image.get(record["image"], {"detections": []})["detections"]
            if det["class"] == "Person" and det["confidence"] >= confidence
        ]
        matched = {index for _, index in match_detections(detections, boxes, match_iou)}
        for index, box in enumerate(boxes):
            band = height_band(box["height_px"])
            totals[band] += 1
            if index in matched:
                found[band] += 1
    bands = []
    for name, low, high in SIZE_BANDS:
        total = totals[name]
        if total == 0:
            continue
        bands.append(
            {
                "band": name,
                "min_height_px": low,
                "max_height_px": None if high == math.inf else high,
                "ground_truth_boxes": total,
                "detected": found[name],
                "recall": round(found[name] / total, 4),
                "recall_ci95": wilson_interval(found[name], total),
            }
        )
    return {"bands": bands, "ground_truth_boxes": sum(totals.values())}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--dataset", required=True, help="dataset root holding data.yaml and <split>/images"
    )
    parser.add_argument("--split", default="test", help="split directory name (default: test)")
    parser.add_argument("--weights", default="Model/ppe.pt")
    parser.add_argument("--confidence", type=float, default=0.50, help="DETECTION_CONFIDENCE")
    parser.add_argument(
        "--negative-confidence", type=float, default=0.60, help="DETECTION_NEGATIVE_CONFIDENCE"
    )
    parser.add_argument("--match-iou", type=float, default=0.50)
    parser.add_argument(
        "--exclude-stem",
        action="append",
        default=[],
        help="skip these image stems; the artifact records every one it removed and what it carried",
    )
    parser.add_argument("--json-out", default="", help="write the artifact here instead of stdout")
    args = parser.parse_args()

    dataset_root = Path(args.dataset)
    split_dir = dataset_root / args.split
    weights = Path(args.weights)
    if not weights.is_file():
        raise SystemExit(f"No checkpoint at {weights}. This script never downloads weights.")
    if not split_dir.joinpath("images").is_dir():
        raise SystemExit(f"{split_dir}/images does not exist")

    names, document = read_dataset_yaml(dataset_root / "data.yaml")
    all_images = sorted(split_dir.joinpath("images").glob("*.jpg"))
    excluded_stems = set(args.exclude_stem)
    excluded_detail = []
    for stem in sorted(excluded_stems):
        label = split_dir.joinpath("labels", stem + ".txt")
        if not label.is_file():
            raise SystemExit(
                f"--exclude-stem {stem}: no label file, so nothing can be disclosed about it"
            )
        counts = Counter(
            names[int(float(line.split()[0]))].strip().lower()
            for line in label.read_text().splitlines()
            if len(line.split()) == 5
        )
        excluded_detail.append(
            {"image": stem, "ground_truth_boxes_by_class": dict(sorted(counts.items()))}
        )
    if excluded_stems:
        missing = excluded_stems - {path.stem for path in all_images}
        if missing:
            raise SystemExit(
                f"--exclude-stem names images that are not in the split: {sorted(missing)}"
            )

    images, labels, used_boxes, skipped_boxes, problems = load_split(
        split_dir, names, excluded_stems
    )
    if problems:
        raise SystemExit("Dataset problems: " + "; ".join(sorted(set(problems))[:5]))

    ground_truth = build_ground_truth(images, labels, names)
    predictions, model_class_names = collect_predictions(images, names, weights)

    from app.core.model_policy import APPROVED_MODEL_SHA256
    from app.core.ppe import canonical_class_name, capability_report

    checkpoint_class_names = model_class_names
    model_class_names = sorted({box["class"] for record in ground_truth for box in record["boxes"]})
    for class_name in model_class_names:
        if canonical_class_name(class_name) != class_name:
            raise SystemExit(
                f"Model class {class_name!r} does not normalize to itself; check the class map"
            )

    metrics = score(
        ground_truth,
        predictions,
        model_class_names,
        args.confidence,
        args.negative_confidence,
        args.match_iou,
    )
    negatives = [name for name in model_class_names if name.startswith("NO-")]
    size_bands = person_size_bands(ground_truth, predictions, args.confidence, args.match_iou)

    roboflow = document.get("roboflow") or {}
    project = str(roboflow.get("project") or dataset_root.name)
    notes = DATASET_NOTES.get(project, {})
    image_sizes = sorted({(record["width"], record["height"]) for record in ground_truth})
    unmeasured = [
        name
        for name in checkpoint_class_names
        if name not in model_class_names and name not in {"Mask", "NO-Mask"}
    ]
    import torch
    import ultralytics

    artifact = {
        "artifact": ARTIFACT_KIND,
        "artifact_version": ARTIFACT_VERSION,
        "dataset": {
            "name": project,
            "title": str(notes.get("title") or project),
            "version": str(roboflow.get("version") or ""),
            "workspace": str(roboflow.get("workspace") or ""),
            "split": args.split,
            "source_url": str(roboflow.get("url") or ""),
            "licence": str(roboflow.get("license") or ""),
            "licence_statement_source": "data.yaml roboflow.license and README.dataset.txt, both shipped with the export",
            "licence_url": str(notes.get("licence_url") or ""),
            "citation": str(notes.get("citation") or ""),
            "attribution": (
                "Dataset as published on Roboflow Universe under CC BY 4.0. Images and annotations are "
                "used unchanged; this script only renames the dataset's classes to the model's class "
                "names and drops the classes it lists as excluded."
            ),
            "images_in_split": len(all_images),
            "images_excluded": excluded_detail,
            "images_scored": len(ground_truth),
            "images": len(ground_truth),
            "image_sizes": [{"width": width, "height": height} for width, height in image_sizes],
            "ground_truth_boxes_scored": sum(used_boxes.values()),
            "ground_truth_boxes_by_class": dict(sorted(used_boxes.items())),
            "ground_truth_boxes_excluded": dict(sorted(skipped_boxes.items())),
            "ground_truth_boxes_excluded_total": sum(skipped_boxes.values()),
            "class_map": dict(sorted(DATASET_TO_MODEL_CLASS.items())),
            "excluded_classes": dict(sorted(EXCLUDED_DATASET_CLASSES.items())),
            "fingerprint_sha256": dataset_fingerprint(images, labels),
        },
        "model": {
            "path": str(weights),
            "sha256": sha256_file(weights),
            "matches_approved_pin": sha256_file(weights) == APPROVED_MODEL_SHA256,
            "approved_pin": APPROVED_MODEL_SHA256,
            "class_names": checkpoint_class_names,
            "backend": "ultralytics YOLO, CPU",
        },
        "method": {
            "inference": "the product's own call: ultralytics YOLO at image size 640, NMS IoU 0.7, CPU",
            "detections_collected_at_confidence": DETECTION_CONFIDENCE_FLOOR,
            "product_threshold": args.confidence,
            "negative_threshold": args.negative_confidence,
            "match_iou": args.match_iou,
            "matching": "greedy per class in descending confidence, each ground-truth box used once",
            "ap": "101-point interpolated average precision",
            "map": "mean of AP50 over the classes that have ground truth in this split",
            "size_bands": "Person box height in pixels of the frame handed to the model, upper bound exclusive",
        },
        "overall": {
            "mAP50_all_detections": metrics["mAP50_all_detections"],
            "mAP50_at_product_threshold": metrics["mAP50_at_product_threshold"],
            "classes_scored": metrics["classes_scored"],
        },
        "per_class": metrics["per_class"],
        "negative_classes_at_alert_threshold": negative_recall(
            ground_truth, predictions, negatives, args.negative_confidence, args.match_iou
        ),
        "negative_classes_after_conflict_resolution": resolved_negative_recall(
            ground_truth, predictions, negatives, args.confidence, args.match_iou
        ),
        "person_recall_by_size": size_bands,
        # What the checkpoint can and cannot do, computed from the names it emits by the
        # same function the API and the console read. The accuracy page quotes this block
        # instead of describing capabilities by hand.
        "capabilities": capability_report(checkpoint_class_names),
        "coverage": {
            "model_classes": checkpoint_class_names,
            "measured_in_this_split": model_class_names,
            "unmeasured_no_ground_truth": unmeasured,
            "ignored_by_the_product": ["Mask", "NO-Mask"],
            "note": (
                "A class absent from this list has no ground-truth box in this split, so nothing here "
                "says anything about it. No number in this artifact is a mean over a class that was "
                "not measured."
            ),
        },
        "environment": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "ultralytics": ultralytics.__version__,
            "torch": torch.__version__,
            "script_sha256": sha256_file(Path(__file__).resolve()),
        },
    }

    text = json.dumps(artifact, indent=2, sort_keys=True) + "\n"
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
        print(f"wrote {out} ({len(text)} bytes)")
    else:
        print(text)

    print(
        f"{len(ground_truth)} images, {sum(used_boxes.values())} scored ground-truth boxes, "
        f"mAP50 {artifact['overall']['mAP50_all_detections']} (all detections) / "
        f"{artifact['overall']['mAP50_at_product_threshold']} (at conf {args.confidence})",
        file=sys.stderr,
    )
    for class_name, values in artifact["per_class"].items():
        print(
            f"  {class_name:16s} gt {values['ground_truth_boxes']:4d}  ap50 {values['ap50_all_detections']:.4f}  "
            f"recall@thr {values['recall_at_threshold']:.4f}",
            file=sys.stderr,
        )
    for band in artifact["person_recall_by_size"]["bands"]:
        print(
            f"  person {band['band']:18s} gt {band['ground_truth_boxes']:4d}  recall {band['recall']:.4f}",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
