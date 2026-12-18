"""Measure what the checkpoint does on heads that are covered but not by a hardhat.

Why this file exists: ``docs/CAMERA_PLACEMENT.md`` says a worker in a cloth cap can pass
unnoticed, and until now that rested on two single frames. A blind spot described from two
frames cannot be sized, cannot be compared with a fix, and cannot be told to a client as a
number. This script turns it into counts over a stated denominator: for each labelled head,
the highest ``NO-Hardhat`` and ``Hardhat`` confidence on that head at the product's own
thresholds, grouped by what the head is actually wearing.

What it measures:

* per head-covering type, how many heads raise ``NO-Hardhat`` at
  ``DETECTION_NEGATIVE_CONFIDENCE`` (the alert floor) and how many do not, with the
  confidence distribution behind each count;
* how many of those heads show a ``Hardhat`` at ``DETECTION_CONFIDENCE`` (the display
  threshold) instead - the false-compliance direction;
* what a head-region rule would do on the same heads: for every ``Person`` box, the top
  ``--head-region-fraction`` of the box is the head region, and the rule fires when no
  ``Hardhat`` is displayed there. The same run therefore reports the rule's false
  positives on heads that really are wearing a hardhat.

What it does not do: it does not train, download images, or choose a dataset. The manifest
names every image, its head box, its label and where it came from; the images must already
be on disk. The label is a human reading of the photograph, and the manifest is the record
of who read what - a number here is only as good as those labels.

Usage:
    python scripts/measure_head_covering.py \
        --manifest docs/accuracy/head-covering/manifest.json \
        --weights Model/ppe.pt \
        --json-out docs/accuracy/head-covering-2026-12-18.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

DETECTIONS_FLOOR = 0.01
MATCH_IOU = 0.25


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iou(a: list[float], b: list[float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _centre_inside(box: list[float], region: list[float]) -> bool:
    cx = (box[0] + box[2]) / 2
    cy = (box[1] + box[3]) / 2
    return region[0] <= cx <= region[2] and region[1] <= cy <= region[3]


def _head_region(person: list[float], fraction: float) -> list[float]:
    x1, y1, x2, y2 = person
    height = y2 - y1
    return [x1, y1, x2, y1 + fraction * height]


def _stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(values),
        "min": round(ordered[0], 3),
        "p25": round(ordered[len(ordered) // 4], 3),
        "median": round(statistics.median(ordered), 3),
        "p75": round(ordered[(3 * len(ordered)) // 4], 3),
        "max": round(ordered[-1], 3),
    }


def _best_head_match(boxes: list[dict], head: list[float]) -> float:
    """Highest confidence of a class box that belongs to this head."""
    best = 0.0
    for box in boxes:
        if _iou(box["xyxy"], head) >= MATCH_IOU or _centre_inside(box["xyxy"], head):
            best = max(best, box["confidence"])
    return best


def _person_for_head(persons: list[list[float]], head: list[float]) -> list[float] | None:
    """The person box whose head region is this head: best overlap, else smallest container."""
    if not persons:
        return None
    cx = (head[0] + head[2]) / 2
    cy = (head[1] + head[3]) / 2
    containing = [p for p in persons if p[0] <= cx <= p[2] and p[1] <= cy <= p[3]]
    if containing:
        return min(containing, key=lambda p: (p[2] - p[0]) * (p[3] - p[1]))
    return max(persons, key=lambda p: _iou(p, head))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="labelled head manifest (JSON list)")
    parser.add_argument(
        "--images-root",
        default=str(Path.home() / "data"),
        help="directory the manifest's relative image paths resolve against",
    )
    parser.add_argument("--weights", default="Model/ppe.pt")
    parser.add_argument("--json-out", default="", help="write the artifact here instead of stdout")
    parser.add_argument(
        "--display-confidence", type=float, default=0.50, help="DETECTION_CONFIDENCE"
    )
    parser.add_argument(
        "--alert-confidence", type=float, default=0.60, help="DETECTION_NEGATIVE_CONFIDENCE"
    )
    parser.add_argument("--head-region-fraction", type=float, default=0.22)
    parser.add_argument("--imgsz", type=int, default=640)
    args = parser.parse_args()

    from ultralytics import YOLO

    manifest_path = Path(args.manifest)
    rows = json.loads(manifest_path.read_text())
    weights = Path(args.weights)
    model = YOLO(str(weights))
    names = {int(k): v for k, v in model.names.items()}

    cache: dict[str, list[dict]] = {}
    results = []
    for row in rows:
        image_path = str(Path(args.images_root) / row["image"])
        if image_path not in cache:
            prediction = model.predict(
                image_path, imgsz=args.imgsz, conf=DETECTIONS_FLOOR, verbose=False
            )[0]
            boxes = []
            for box in prediction.boxes:
                boxes.append(
                    {
                        "class": names[int(box.cls[0])],
                        "confidence": round(float(box.conf[0]), 4),
                        "xyxy": [round(float(v), 2) for v in box.xyxy[0].tolist()],
                    }
                )
            cache[image_path] = boxes
        boxes = cache[image_path]
        head = [float(v) for v in row["head_box"]]

        neg_boxes = [b for b in boxes if b["class"] == "NO-Hardhat"]
        pos_boxes = [b for b in boxes if b["class"] == "Hardhat"]
        person_boxes = [b["xyxy"] for b in boxes if b["class"] == "Person"]

        neg_conf = _best_head_match(neg_boxes, head)
        pos_conf = _best_head_match(pos_boxes, head)

        person = _person_for_head(person_boxes, head)
        rule_fires = None
        if person is not None:
            region = _head_region(person, args.head_region_fraction)
            hardhat_on_region = any(
                b["confidence"] >= args.display_confidence and _centre_inside(b["xyxy"], region)
                for b in pos_boxes
            )
            rule_fires = not hardhat_on_region

        results.append(
            {
                "id": row["id"],
                "type": row["type"],
                "source": row.get("source", ""),
                "page_url": row.get("page_url", ""),
                "license": row.get("license", ""),
                "no_hardhat_confidence": round(neg_conf, 3),
                "hardhat_confidence": round(pos_conf, 3),
                "alerted": neg_conf >= args.alert_confidence,
                "displayed_hardhat": pos_conf >= args.display_confidence,
                "person_found": person is not None,
                "head_region_rule_fires": rule_fires,
            }
        )

    by_type: dict[str, list[dict]] = defaultdict(list)
    for item in results:
        by_type[item["type"]].append(item)

    table = {}
    for label, items in sorted(by_type.items()):
        alerted = [i for i in items if i["alerted"]]
        table[label] = {
            "heads": len(items),
            "no_hardhat_at_alert_floor": len(alerted),
            "not_alerted": len(items) - len(alerted),
            "rate_at_alert_floor": round(len(alerted) / len(items), 4) if items else None,
            "displayed_hardhat_instead": sum(1 for i in items if i["displayed_hardhat"]),
            "no_hardhat_confidence": _stats([i["no_hardhat_confidence"] for i in items]),
            "head_region_rule_fires": sum(1 for i in items if i["head_region_rule_fires"]),
            "head_region_rule_fires_rate": (
                round(sum(1 for i in items if i["head_region_rule_fires"]) / len(items), 4)
                if items
                else None
            ),
        }

    artifact = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "weights": {
            "path": str(weights),
            "sha256": _sha256(weights),
            "size_bytes": weights.stat().st_size,
            "classes": [names[k] for k in sorted(names)],
        },
        "manifest": {
            "path": str(manifest_path),
            "sha256": _sha256(manifest_path),
            "heads": len(rows),
        },
        "thresholds": {
            "display_confidence": args.display_confidence,
            "alert_confidence": args.alert_confidence,
            "head_region_fraction": args.head_region_fraction,
            "match_iou": MATCH_IOU,
            "detections_floor": DETECTIONS_FLOOR,
        },
        "table": table,
        "heads": results,
    }

    payload = json.dumps(artifact, indent=2)
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(payload + "\n")
        print(f"wrote {args.json_out}")
    else:
        print(payload)

    header = "| Head covering | Heads | NO-Hardhat at 0.60 | Not alerted | Rate | Hardhat shown instead | Rule fires |"
    print(header)
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for label, row in table.items():
        print(
            f"| {label} | {row['heads']} | {row['no_hardhat_at_alert_floor']} | {row['not_alerted']} | "
            f"{row['rate_at_alert_floor']} | {row['displayed_hardhat_instead']} | "
            f"{row['head_region_rule_fires']} |"
        )


if __name__ == "__main__":
    main()
