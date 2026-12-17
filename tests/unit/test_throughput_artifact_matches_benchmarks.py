"""docs/THROUGHPUT.md must quote docs/benchmarks/*.json, not a remembered version.

The first version of this document swapped the two batching tables between its own
artifacts, and nothing in the repository noticed. This test parses the document's tables
and compares every cell with the JSON the table claims to come from.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOC = (ROOT / "docs" / "THROUGHPUT.md").read_text(encoding="utf-8")
FP32 = json.loads((ROOT / "docs" / "benchmarks" / "throughput_fp32.json").read_text())
INT8 = json.loads((ROOT / "docs" / "benchmarks" / "throughput_int8.json").read_text())


def _numeric_rows(after: str, count: int) -> list[list[str]]:
    start = DOC.index(after)
    rows: list[list[str]] = []
    for line in DOC[start:].splitlines():
        if re.match(r"^\| \d+ \|", line):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
            if len(rows) == count:
                break
    return rows


@pytest.mark.parametrize(
    ("label", "heading", "report"),
    [("fp32", "fp32 ONNX export", FP32), ("int8", "int8 QDQ export -", INT8)],
)
def test_every_camera_row_matches_its_artifact(label, heading, report):
    rows = _numeric_rows(heading, 3)
    assert len(rows) == len(report["camera_runs"]) == 3

    for row, run in zip(rows, report["camera_runs"], strict=True):
        cameras, per_camera, aggregate, completed, dropped = row
        assert int(cameras) == run["cameras"]
        assert float(per_camera) == pytest.approx(run["per_camera_fps_mean"], abs=0.01)
        assert float(aggregate) == pytest.approx(run["aggregate_fps"], abs=0.01)
        assert int(completed) == run["inferences_completed"]
        assert int(dropped) == run["frames_dropped"]


@pytest.mark.parametrize("report", [FP32, INT8], ids=["fp32", "int8"])
def test_every_batching_cell_matches_the_graph_the_block_names(report):
    assert report["batching"]["model_filename"] in DOC
    for entry in report["batching"]["results"]:
        assert str(entry["frames_per_second"]) in DOC


@pytest.mark.parametrize("report", [FP32, INT8], ids=["fp32", "int8"])
def test_every_latency_figure_matches(report):
    for field in ("mean_ms", "p50_ms", "p95_ms"):
        assert f"{report['latency'][field]} ms" in DOC


def test_the_batching_numbers_are_labelled_as_session_only():
    """They sit above the end-to-end ceiling, so the document has to say why."""
    assert "session.run` alone" in DOC
    assert "must not be read as achievable through the pipeline" in DOC


def test_the_document_names_the_model_behind_each_camera_table():
    assert FP32["model"]["filename"] in DOC
    assert INT8["model"]["filename"] in DOC
