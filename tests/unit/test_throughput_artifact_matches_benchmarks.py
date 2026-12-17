"""docs/THROUGHPUT.md must quote docs/benchmarks/*.json, cell by cell.

The first version of this document swapped the two batching tables between its own
artifacts and nothing noticed. A substring check does not catch that either: a number
appearing somewhere in the document cannot tell one column from another, or one export
from the other. So every table is parsed by row and column and compared with the export
that row or column names.

The commit that introduced this file records the mutations it was proved against:
swapping the batching columns, swapping the latency rows, and swapping the two-camera
model/wait cells each turned the suite red.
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

# The export label each document row uses, mapped to the artifact it must match.
EXPORTS = {"fp32": FP32, "int8": INT8}


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table(header: str) -> list[list[str]]:
    """The rows under the table whose header line contains ``header``, separator dropped."""
    lines = DOC.splitlines()
    start = next(
        index for index, line in enumerate(lines) if header in line and line.startswith("|")
    )
    rows: list[list[str]] = []
    for line in lines[start + 1 :]:
        if not line.startswith("|"):
            break
        if set(line.replace("|", "").replace(" ", "")) <= {"-", ":"}:
            continue  # the markdown separator
        rows.append(_cells(line))
    return rows


def _numbers(text: str) -> list[float]:
    return [float(value) for value in re.findall(r"\d+(?:\.\d+)?", text)]


def _pairs(text: str) -> list[tuple[float, float]]:
    """Read "model / wait" pairs, joined by "and" or a comma."""
    return [
        (float(model), float(wait))
        for model, wait in re.findall(r"(\d+(?:\.\d+)?)\s*(?:ms)?\s*/\s*(\d+(?:\.\d+)?)", text)
    ]


@pytest.mark.parametrize(
    ("label", "heading", "report"),
    [("fp32", "fp32 ONNX export", FP32), ("int8", "int8 QDQ export -", INT8)],
)
def test_every_camera_row_matches_its_artifact(label, heading, report):
    start = DOC.index(heading)
    rows = []
    for line in DOC[start:].splitlines():
        if re.match(r"^\| \d+ \|", line):
            rows.append(_cells(line))
            if len(rows) == 3:
                break

    assert len(rows) == len(report["camera_runs"]) == 3
    for row, run in zip(rows, report["camera_runs"], strict=True):
        cameras, per_camera, aggregate, completed, dropped = row
        assert int(cameras) == run["cameras"]
        assert float(per_camera) == pytest.approx(run["per_camera_fps_mean"], abs=0.01)
        assert float(aggregate) == pytest.approx(run["aggregate_fps"], abs=0.01)
        assert int(completed) == run["inferences_completed"]
        assert int(dropped) == run["frames_dropped"]


def test_the_batching_table_compares_by_column_to_the_graph_in_its_header():
    header = next(line for line in DOC.splitlines() if line.startswith("| Batch size |"))
    # Each column names the export it comes from, and that export's artifact says the same.
    assert FP32["batching"]["model_filename"] in header.split("|")[2]
    assert INT8["batching"]["model_filename"] in header.split("|")[3]

    rows = _table("| Batch size |")
    assert rows, "the batching table is missing"

    for row in rows:
        batch_size, fp32_cell, int8_cell = row
        for cell, report in ((fp32_cell, FP32), (int8_cell, INT8)):
            entry = next(
                item
                for item in report["batching"]["results"]
                if item["batch_size"] == int(batch_size)
            )
            assert float(cell) == pytest.approx(entry["frames_per_second"], abs=0.01), (
                f"batch {batch_size} in the {report['batching']['model_filename']} column"
            )


def test_the_latency_table_compares_each_row_with_its_export():
    rows = _table("| Export |")
    assert len(rows) == 2

    for row in rows:
        export, mean, p50, p95, ceiling = row
        report = EXPORTS["int8" if export.startswith("int8") else "fp32"]
        latency = report["latency"]
        assert float(mean.removesuffix(" ms")) == pytest.approx(latency["mean_ms"], abs=0.05)
        assert float(p50.removesuffix(" ms")) == pytest.approx(latency["p50_ms"], abs=0.05)
        assert float(p95.removesuffix(" ms")) == pytest.approx(latency["p95_ms"], abs=0.05)
        assert float(ceiling.removesuffix(" fps")) == pytest.approx(
            1000 / latency["mean_ms"], abs=0.1
        )


def test_the_model_and_wait_table_compares_every_camera_with_its_export():
    rows = _table("| Cameras | fp32 model / wait |")
    assert len(rows) == 3

    for row in rows:
        cameras, fp32_cell, int8_cell = row
        for cell, report in ((fp32_cell, FP32), (int8_cell, INT8)):
            run = next(item for item in report["camera_runs"] if item["cameras"] == int(cameras))
            recorded = [
                (values["model_ms"], values["queue_wait_ms"])
                for _, values in sorted(run["inference"]["cameras"].items())
            ]
            printed = _pairs(cell)
            assert len(printed) == len(recorded), (
                f"{cameras} cameras, {report['model']['filename']}"
            )
            for (model, wait), (recorded_model, recorded_wait) in zip(
                printed, recorded, strict=True
            ):
                assert model == pytest.approx(recorded_model, abs=0.05)
                assert wait == pytest.approx(recorded_wait, abs=0.05)


def test_the_batching_numbers_are_labelled_as_session_only():
    """They sit above the end-to-end ceiling, so the document has to say why."""
    assert "session.run` alone" in DOC
    assert "must not be read as achievable through the pipeline" in DOC


def test_the_document_names_the_model_behind_each_camera_table():
    assert FP32["model"]["filename"] in DOC
    assert INT8["model"]["filename"] in DOC
