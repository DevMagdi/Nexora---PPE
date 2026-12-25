"""Reproduce the table behind ``HELMET_SURE_CONFIDENCE`` in ``app/core/head_state.py``.

Why this file exists: the product now refuses to call a head ``helmet`` unless the hardhat
evidence clears a confidence band, and a band nobody can re-derive is a number a client has to
take on trust. This script reads the labelled heads the repository already stores
(``docs/accuracy/head-covering-2026-12-18.json``, 81 heads: 28 bare, 7 caps, 9 cloth caps, 10
hijabs, 2 turbans, 25 hardhats) and classifies each one with the product's own rule, so the
trade the band makes is a table anyone can regenerate.

What it measures, per band:

* how many covered heads (cap, cloth cap, hijab, turban) still come out ``helmet`` - the false
  compliance the rule exists to reduce;
* how many genuinely helmeted heads still come out ``helmet`` - what the band costs;
* how many bare heads still come out ``no_helmet`` - the alert direction, which the band does
  not touch at all, because the negative floor decides that branch.

What it cannot do: the artifact stores the best ``Hardhat`` and ``NO-Hardhat`` confidence per
head, not the box geometry, so the head-region gates in ``helmet_sits_on_head`` are not
exercised here. The band is the only thing this table tunes, and the geometry gates are stated
in the module as plausibility gates rather than fitted thresholds.

Usage:
    python scripts/tune_head_state_band.py
    python scripts/tune_head_state_band.py --artifact docs/accuracy/head-covering-2026-12-18.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.core.head_state import (
    HELMET,
    HELMET_SURE_CONFIDENCE,
    NO_HELMET,
    UNCERTAIN,
)

# The heads that are covered by something that is not a hardhat: the false-compliance direction.
COVERED_TYPES = ("cap", "cloth", "hijab", "turban")
DEFAULT_BANDS = (0.50, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90)


def classify(head: dict, band: float) -> str:
    """One head through the product's rule, at one band, from the artifact's confidences.

    The artifact records the best confidence each class reached on that head, which is the same
    evidence ``assess_heads`` sees once the conflict resolver has kept one box per head. A head
    that carries a negative box at or above the alert floor is a violation whatever the band
    says, exactly as in the product.
    """
    if head["no_hardhat_confidence"] >= 0.60:
        return NO_HELMET
    if head["hardhat_confidence"] >= band:
        return HELMET
    return UNCERTAIN


def table(heads: list[dict], bands) -> list[dict]:
    rows = []
    for band in bands:
        states = {head["id"]: classify(head, band) for head in heads}
        covered = [head for head in heads if head["type"] in COVERED_TYPES]
        hardhat = [head for head in heads if head["type"] == "hardhat"]
        bare = [head for head in heads if head["type"] == "bare"]
        rows.append(
            {
                "band": band,
                "covered_false_compliant": sum(1 for h in covered if states[h["id"]] == HELMET),
                "covered": len(covered),
                "helmet_confirmed": sum(1 for h in hardhat if states[h["id"]] == HELMET),
                "helmet_uncertain": sum(1 for h in hardhat if states[h["id"]] == UNCERTAIN),
                "hardhat": len(hardhat),
                "bare_no_helmet": sum(1 for h in bare if states[h["id"]] == NO_HELMET),
                "bare": len(bare),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artifact",
        default="docs/accuracy/head-covering-2026-12-18.json",
        help="the labelled head artifact to read",
    )
    args = parser.parse_args()

    artifact = json.loads(Path(args.artifact).read_text())
    heads = artifact["heads"]
    bands = sorted({*DEFAULT_BANDS, HELMET_SURE_CONFIDENCE})
    rows = table(heads, bands)

    print(
        f"artifact: {args.artifact} "
        f"({artifact['manifest']['heads']} heads, weights {artifact['weights']['sha256'][:8]})"
    )
    print(
        "| Hardhat band | Covered heads shown as helmet | Helmeted heads confirmed | "
        "Helmeted heads uncertain | Bare heads with a violation |"
    )
    print("| --- | --- | --- | --- | --- |")
    for row in rows:
        marker = " (in use)" if row["band"] == HELMET_SURE_CONFIDENCE else ""
        print(
            f"| {row['band']:.2f}{marker} | "
            f"{row['covered_false_compliant']} of {row['covered']} | "
            f"{row['helmet_confirmed']} of {row['hardhat']} | "
            f"{row['helmet_uncertain']} of {row['hardhat']} | "
            f"{row['bare_no_helmet']} of {row['bare']} |"
        )


if __name__ == "__main__":
    main()
