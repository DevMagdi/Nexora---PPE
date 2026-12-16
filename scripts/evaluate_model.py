#!/usr/bin/env python3
"""Measure a PPE checkpoint on a folder of images.

Two modes, chosen by whether labels are supplied:

* with YOLO-format labels (``--labels DIR``, one ``<stem>.txt`` per image, rows of
  ``class cx cy w h`` normalised): per-class precision, recall, AP@0.50 and mAP@0.50,
  plus a plain-language summary of the classes it gets wrong;
* without labels: detection counts per class, confidence distribution and the images
  where nothing was found, so real site photos can be eyeballed.

This tool reports what the checkpoint does. It never invents a number: with no labels
there is no accuracy figure, only counts. It also never downloads weights.

Usage:
    python scripts/evaluate_model.py --weights Model/ppe.pt --images /data/site-photos
    python scripts/evaluate_model.py --weights Model/ppe.pt --images /data/val \
        --labels /data/val/labels --json out/eval.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
IOU_MATCH = 0.5


def iou(
    box_a: tuple[float, float, float, float], box_b: tuple[float, float, float, float]
) -> float:
    """Intersection over union of two xyxy boxes."""
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    inter_w = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    inter_h = max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = inter_w * inter_h
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def load_label_file(
    path: Path, width: int, height: int
) -> list[tuple[int, tuple[float, float, float, float]]]:
    """Read one YOLO label file into pixel-space xyxy boxes."""
    boxes: list[tuple[int, tuple[float, float, float, float]]] = []
    if not path.is_file():
        return boxes
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        class_id = int(float(parts[0]))
        cx, cy, bw, bh = (float(value) for value in parts[1:5])
        x1 = (cx - bw / 2) * width
        y1 = (cy - bh / 2) * height
        x2 = (cx + bw / 2) * width
        y2 = (cy + bh / 2) * height
        boxes.append((class_id, (x1, y1, x2, y2)))
    return boxes


def average_precision(matches: list[tuple[float, bool]], total_ground_truth: int) -> float:
    """All-point interpolated AP from confidence-sorted (confidence, is_true_positive).

    Follows the standard envelope method: precision is made monotonic from the right,
    then integrated over recall.
    """
    if total_ground_truth == 0 or not matches:
        return 0.0
    ordered = sorted(matches, key=lambda item: item[0], reverse=True)
    true_positives = 0
    false_positives = 0
    recalls: list[float] = []
    precisions: list[float] = []
    for _confidence, is_tp in ordered:
        if is_tp:
            true_positives += 1
        else:
            false_positives += 1
        recalls.append(true_positives / total_ground_truth)
        precisions.append(true_positives / (true_positives + false_positives))

    envelope = [0.0, *precisions, 0.0]
    for index in range(len(envelope) - 3, -1, -1):
        envelope[index] = max(envelope[index], envelope[index + 1])
    boundaries = [0.0, *recalls, 1.0]
    ap = 0.0
    for index in range(len(boundaries) - 1):
        ap += (boundaries[index + 1] - boundaries[index]) * envelope[index + 1]
    return ap


def score_predictions(
    predictions: list[dict[str, Any]],
    ground_truth: dict[str, list[tuple[int, tuple[float, float, float, float]]]],
    class_names: dict[int, str],
) -> dict[str, Any]:
    """Greedy IoU matching per class; returns per-class precision, recall and AP@0.5."""
    by_class: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for item in predictions:
        by_class[item["class_id"]].append(item)

    per_class: dict[str, Any] = {}
    for class_id, name in sorted(class_names.items()):
        gt_by_image = {
            image: [box for cid, box in boxes if cid == class_id]
            for image, boxes in ground_truth.items()
        }
        gt_total = sum(len(boxes) for boxes in gt_by_image.values())
        if gt_total == 0:
            continue
        predictions_for_class = sorted(
            by_class.get(class_id, []), key=lambda p: p["confidence"], reverse=True
        )
        matched: dict[str, set[int]] = defaultdict(set)
        matches: list[tuple[float, bool]] = []
        for prediction in predictions_for_class:
            boxes = gt_by_image.get(prediction["image"], [])
            best_index = None
            best_iou = 0.0
            for index, box in enumerate(boxes):
                if index in matched[prediction["image"]]:
                    continue
                overlap = iou(prediction["box"], box)
                if overlap > best_iou:
                    best_iou = overlap
                    best_index = index
            if best_index is not None and best_iou >= IOU_MATCH:
                matched[prediction["image"]].add(best_index)
                matches.append((prediction["confidence"], True))
            else:
                matches.append((prediction["confidence"], False))

        true_positives = sum(1 for _confidence, is_tp in matches if is_tp)
        false_positives = len(matches) - true_positives
        false_negatives = gt_total - true_positives
        per_class[name] = {
            "ground_truth": gt_total,
            "predictions": len(predictions_for_class),
            "true_positives": true_positives,
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "precision": round(true_positives / len(matches), 4) if matches else 0.0,
            "recall": round(true_positives / gt_total, 4) if gt_total else 0.0,
            "ap50": round(average_precision(matches, gt_total), 4),
        }

    map50 = (
        round(statistics.fmean(item["ap50"] for item in per_class.values()), 4)
        if per_class
        else 0.0
    )
    return {"per_class": per_class, "map50": map50}


def summarise(scored: dict[str, Any]) -> list[str]:
    """Plain-language lines about the weakest classes."""
    lines: list[str] = []
    per_class = scored["per_class"]
    if not per_class:
        return ["No labelled class had any ground-truth box, so there is no accuracy figure."]
    worst = sorted(per_class.items(), key=lambda item: item[1]["ap50"])
    for name, stats in worst:
        if stats["ap50"] >= 0.75:
            continue
        if stats["recall"] < 0.5:
            lines.append(
                f"{name}: misses more than half of what is there "
                f"(recall {stats['recall']:.2f}, {stats['false_negatives']} missed boxes)."
            )
        elif stats["precision"] < 0.5:
            lines.append(
                f"{name}: reports things that are not there "
                f"(precision {stats['precision']:.2f}, {stats['false_positives']} false boxes)."
            )
        else:
            lines.append(f"{name}: weak overall (AP50 {stats['ap50']:.2f}).")
    if not lines:
        lines.append("Every labelled class reaches AP50 0.75 or better on this folder.")
    return lines


def collect_images(images_dir: Path, limit: int | None) -> list[Path]:
    files = sorted(p for p in images_dir.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
    return files[:limit] if limit else files


def run(args: argparse.Namespace) -> int:
    try:
        from ultralytics import YOLO  # noqa: PLC0415 - optional heavy dependency
    except ImportError:
        print(
            "Ultralytics is not installed. Install the inference dependencies first: "
            "pip install -r requirements/base.txt",
            file=sys.stderr,
        )
        return 2

    weights = Path(args.weights)
    if not weights.is_file():
        print(f"Weights not found: {weights}", file=sys.stderr)
        return 2
    images = collect_images(Path(args.images), args.limit)
    if not images:
        print(f"No images in {args.images}", file=sys.stderr)
        return 2

    model = YOLO(str(weights))
    declared = {int(key): str(value) for key, value in (model.names or {}).items()}
    print(f"weights: {weights}")
    print(f"classes declared by the checkpoint ({len(declared)}):")
    for class_id, name in sorted(declared.items()):
        print(f"  {class_id:>3} {name}")

    label_dir = Path(args.labels) if args.labels else None
    predictions: list[dict[str, Any]] = []
    ground_truth: dict[str, list[tuple[int, tuple[float, float, float, float]]]] = {}
    per_class_counts: dict[str, int] = defaultdict(int)
    confidences: list[float] = []
    empty_images: list[str] = []

    for path in images:
        result = model.predict(source=str(path), conf=args.conf, iou=args.iou, verbose=False)[0]
        height, width = result.orig_shape
        found = 0
        for box in result.boxes:
            class_id = int(box.cls[0])
            confidence = float(box.conf[0])
            x1, y1, x2, y2 = (float(value) for value in box.xyxy[0])
            predictions.append(
                {
                    "image": path.name,
                    "class_id": class_id,
                    "confidence": confidence,
                    "box": (x1, y1, x2, y2),
                }
            )
            per_class_counts[declared.get(class_id, str(class_id))] += 1
            confidences.append(confidence)
            found += 1
        if found == 0:
            empty_images.append(path.name)
        if label_dir is not None:
            ground_truth[path.name] = load_label_file(label_dir / f"{path.stem}.txt", width, height)

    print(f"\nimages: {len(images)}")
    print(f"detections: {len(predictions)}")
    for name, count in sorted(per_class_counts.items(), key=lambda item: -item[1]):
        print(f"  {name}: {count}")
    if confidences:
        print(
            f"confidence: min {min(confidences):.2f} median {statistics.median(confidences):.2f} "
            f"max {max(confidences):.2f}"
        )
    if empty_images:
        print(f"images with no detection: {len(empty_images)} (e.g. {', '.join(empty_images[:5])})")

    payload: dict[str, Any] = {
        "weights": str(weights),
        "images": len(images),
        "declared_classes": declared,
        "detections": len(predictions),
        "detections_by_class": dict(per_class_counts),
        "empty_images": empty_images,
    }

    if label_dir is not None:
        labelled = sum(len(boxes) for boxes in ground_truth.values())
        print(f"\nlabelled ground-truth boxes: {labelled}")
        if labelled == 0:
            print("No labels found, so no accuracy is reported.")
        else:
            scored = score_predictions(predictions, ground_truth, declared)
            print(f"mAP50: {scored['map50']:.3f}")
            print(
                f"{'class':<20}{'gt':>5}{'pred':>6}{'tp':>5}{'fp':>5}{'fn':>5}{'P':>7}{'R':>7}{'AP50':>7}"
            )
            for name, stats in sorted(
                scored["per_class"].items(), key=lambda item: item[1]["ap50"]
            ):
                print(
                    f"{name:<20}{stats['ground_truth']:>5}{stats['predictions']:>6}"
                    f"{stats['true_positives']:>5}{stats['false_positives']:>5}"
                    f"{stats['false_negatives']:>5}{stats['precision']:>7.2f}"
                    f"{stats['recall']:>7.2f}{stats['ap50']:>7.2f}"
                )
            print("\nwhat this means:")
            for line in summarise(scored):
                print(f"  {line}")
            payload["metrics"] = scored
            payload["summary"] = summarise(scored)

    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(payload, indent=1), encoding="utf-8")
        print(f"\njson written to {args.json}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure a PPE checkpoint on images.")
    parser.add_argument("--weights", required=True, help="Path to a YOLO .pt checkpoint")
    parser.add_argument("--images", required=True, help="Folder of images")
    parser.add_argument("--labels", default=None, help="Optional YOLO label folder")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--iou", type=float, default=0.45)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--json", default=None)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
