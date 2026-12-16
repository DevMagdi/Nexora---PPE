"""Score a checkpoint on the GSNVB construction-safety test set.

Why this file exists: a run in this project reported mAP50 0.115 for a model that
actually scores around 0.60, because the YOLO label class ids were assumed to be the
COCO category ids. They are not. For the image checked, the dataset's COCO annotations
put `helmet` at centre (0.3453, 0.2371) and `person` at (0.3465, 0.4684), while the YOLO
label file for that image carries ids 2 and 0 on those same boxes. Every ground-truth
box was named wrongly, so the score was meaningless.

This script therefore derives the mapping from the dataset itself, by matching every
YOLO line to the nearest COCO annotation and keeping the match only above an IoU
threshold, reports how many lines failed to match, and asserts that the resulting names
are the names the scoring assumes. If the dataset changes or the mapping drifts, it
fails loudly instead of producing a confident wrong number.

Method for the score itself, so the number can be judged: detections come from the
product's own decoder at the product threshold, matching is greedy per class at IoU 0.5,
AP is 101-point interpolated, and mAP50 is the mean over classes that have ground truth.
It is not ultralytics' val implementation, which is exactly why every number produced
here must come from this one script.

Usage:
    python scripts/score_gsnvb.py --images DIR --labels DIR --coco COCO_JSON \
        --model Model/best_int8.onnx [--exclude STEM] [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.onnx_backend import decode, letterbox  # noqa: E402

# What the scoring assumes the dataset's own annotations are called, by YOLO id. The
# guard below proves the assumption against the COCO file on every run.
EXPECTED_YOLO_NAMES = {
    0: "person",
    2: "helmet",
    4: "no-helmet",
    5: "no-vest",
    6: "vest",
}
# Dataset class name -> the model's class name.
MODEL_CLASS_FOR_DATASET = {
    "person": "Person",
    "helmet": "helmet",
    "no-helmet": "no-helmet",
    "no-vest": "no-vest",
    "vest": "vest",
}
MODEL_CLASSES = {
    0: "Person",
    1: "goggles",
    2: "helmet",
    3: "no-goggles",
    4: "no-helmet",
    5: "no-vest",
    6: "vest",
}
MATCH_IOU = 0.5


def box_iou(first, second) -> float:
    ix1, iy1 = max(first[0], second[0]), max(first[1], second[1])
    ix2, iy2 = min(first[2], second[2]), min(first[3], second[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    union = (
        (first[2] - first[0]) * (first[3] - first[1])
        + (second[2] - second[0]) * (second[3] - second[1])
        - inter
    )
    return inter / union if union else 0.0


def derive_mapping(coco_path: Path, labels_dir: Path, iou_threshold: float):
    """Return (yolo_id -> dataset name, residual report)."""
    coco = json.loads(coco_path.read_text())
    names = {category["id"]: category["name"] for category in coco["categories"]}
    by_image: dict[int, list] = {}
    for annotation in coco["annotations"]:
        by_image.setdefault(annotation["image_id"], []).append(annotation)
    images = {image["file_name"]: image for image in coco["images"]}

    votes: dict[int, dict[str, int]] = {}
    matched = 0
    unmatched = 0
    for label_path in sorted(labels_dir.glob("*.txt")):
        info = images.get(label_path.stem + ".jpg")
        if info is None:
            continue
        width, height = info["width"], info["height"]
        annotations = by_image.get(info["id"], [])
        for line in label_path.read_text().splitlines():
            parts = line.split()
            if len(parts) != 5:
                continue
            yolo_id = int(parts[0])
            cx, cy, w, h = (float(value) for value in parts[1:])
            yolo_box = [
                (cx - w / 2) * width,
                (cy - h / 2) * height,
                (cx + w / 2) * width,
                (cy + h / 2) * height,
            ]
            best_name, best_iou = None, 0.0
            for annotation in annotations:
                x, y, aw, ah = annotation["bbox"]
                value = box_iou(yolo_box, [x, y, x + aw, y + ah])
                if value > best_iou:
                    best_name, best_iou = names[annotation["category_id"]], value
            if best_name is None or best_iou < iou_threshold:
                unmatched += 1
                continue
            matched += 1
            votes.setdefault(yolo_id, {})
            votes[yolo_id][best_name] = votes[yolo_id].get(best_name, 0) + 1

    mapping = {yolo_id: max(tally, key=tally.get) for yolo_id, tally in votes.items()}
    residual = {
        "matched": matched,
        "unmatched": unmatched,
        "match_ratio": round(matched / max(matched + unmatched, 1), 4),
        "iou_threshold": iou_threshold,
        "votes": {str(key): value for key, value in sorted(votes.items())},
    }
    return mapping, residual


def guard_mapping(mapping: dict[int, str]) -> None:
    """Fail loudly if the dataset's names are not the names the scoring assumes."""
    for yolo_id, expected in EXPECTED_YOLO_NAMES.items():
        actual = mapping.get(yolo_id)
        if actual != expected:
            raise SystemExit(
                f"Class mapping guard failed: YOLO id {yolo_id} is {actual!r} in this "
                f"dataset, but the scoring assumes {expected!r}. Fix the mapping before "
                f"any number from this script is used."
            )


def average_precision(records, class_name):
    gt_count = sum(1 for record in records for gt in record["gt"] if gt["cls"] == class_name)
    if not gt_count:
        return None
    detections = sorted(
        [
            (det, record)
            for record in records
            for det in record["dets"]
            if det["cls"] == class_name
        ],
        key=lambda pair: -pair[0]["conf"],
    )
    true_positive, false_positive = [], []
    taken = {id(record): set() for record in records}
    for det, record in detections:
        best_index, best_iou = None, 0.0
        for index, gt in enumerate(record["gt"]):
            if gt["cls"] != class_name or index in taken[id(record)]:
                continue
            value = box_iou(det["box"], gt["box"])
            if value > best_iou:
                best_index, best_iou = index, value
        if best_index is not None and best_iou >= MATCH_IOU:
            taken[id(record)].add(best_index)
            true_positive.append(1)
            false_positive.append(0)
        else:
            true_positive.append(0)
            false_positive.append(1)
    if not true_positive:
        return 0.0
    tp = np.cumsum(true_positive)
    fp = np.cumsum(false_positive)
    recall = tp / gt_count
    precision = tp / np.maximum(tp + fp, 1e-9)
    total = 0.0
    for point in np.linspace(0, 1, 101):
        mask = recall >= point
        total += (precision[mask].max() if mask.any() else 0.0) / 101
    return float(total)


def collect(image_paths, labels_dir: Path, mapping, session, input_name, confidence: float):
    records = []
    for image_path in image_paths:
        image = cv2.imread(str(image_path))
        height, width = image.shape[:2]
        gt = []
        label_path = labels_dir / (image_path.stem + ".txt")
        for line in label_path.read_text().splitlines():
            parts = line.split()
            if len(parts) != 5:
                continue
            name = mapping.get(int(parts[0]))
            if name is None or name not in MODEL_CLASS_FOR_DATASET:
                continue
            cx, cy, w, h = (float(value) for value in parts[1:])
            gt.append(
                {
                    "cls": MODEL_CLASS_FOR_DATASET[name],
                    "box": [
                        (cx - w / 2) * width,
                        (cy - h / 2) * height,
                        (cx + w / 2) * width,
                        (cy + h / 2) * height,
                    ],
                }
            )
        blob, scale, left, top = letterbox(image)
        output = session.run(None, {input_name: blob})[0]
        rows = decode(output, MODEL_CLASSES, confidence, scale, left, top, width, height)
        records.append(
            {
                "image": image_path.stem,
                "gt": gt,
                "dets": [
                    {"cls": name, "conf": conf, "box": [x1, y1, x2, y2]}
                    for _, name, conf, x1, y1, x2, y2 in rows
                ],
            }
        )
    return records


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--images", required=True)
    parser.add_argument("--labels", required=True)
    parser.add_argument("--coco", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--confidence", type=float, default=0.45)
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    mapping, residual = derive_mapping(Path(args.coco), Path(args.labels), MATCH_IOU)
    guard_mapping(mapping)

    import onnxruntime as ort

    session = ort.InferenceSession(args.model, providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name
    excluded = set(args.exclude)
    image_paths = [
        path for path in sorted(Path(args.images).glob("*.jpg")) if path.stem not in excluded
    ]
    records = collect(image_paths, Path(args.labels), mapping, session, input_name, args.confidence)
    per_class = {
        name: average_precision(records, name) for name in set(MODEL_CLASS_FOR_DATASET.values())
    }
    scored = {key: value for key, value in per_class.items() if value is not None}
    result = {
        "images": len(records),
        "excluded": args.exclude,
        "gt_boxes": sum(len(record["gt"]) for record in records),
        "detections": sum(len(record["dets"]) for record in records),
        "class_mapping": {str(key): value for key, value in sorted(mapping.items())},
        "mapping_residual": residual,
        "per_class_ap50": {key: round(value, 4) for key, value in sorted(scored.items())},
        "mAP50": round(sum(scored.values()) / len(scored), 4),
        "method": "conf 0.45, IoU 0.5, 101-point interpolated AP, mean over classes with GT",
    }
    print(json.dumps(result, indent=None if args.json else 1))


if __name__ == "__main__":
    main()
