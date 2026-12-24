"""Regenerate docs/permissions/role-scenario-matrix.md from a real run of the suite.

The table is evidence, so it is produced by running the tests, never edited by hand:

    python scripts/role_scenario_matrix.py            # SQLite, the default suite database
    TEST_DATABASE_URL=postgresql+asyncpg://... python scripts/role_scenario_matrix.py

It runs tests/integration/test_role_scenarios.py with NEXORA_SCENARIO_DUMP pointing at a
temporary file, reads the measured cells back, and writes the markdown. Exit status is the
test run's own, so a red suite cannot leave a green-looking table behind.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE = "tests/integration/test_role_scenarios.py"
OUTPUT = ROOT / "docs" / "permissions" / "role-scenario-matrix.md"


def run_suite(dump_path: Path) -> int:
    env = dict(os.environ, NEXORA_SCENARIO_DUMP=str(dump_path))
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", SUITE, "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    sys.stderr.write(completed.stdout[-2000:])
    return completed.returncode


def render(cells: list[dict]) -> str:
    roles: OrderedDict[str, None] = OrderedDict()
    scenarios: OrderedDict[str, None] = OrderedDict()
    for cell in cells:
        roles.setdefault(cell["role"], None)
        scenarios.setdefault(cell["scenario"], None)

    index = {(c["role"], c["scenario"]): c for c in cells}
    lines = [
        "# Every role against every action, measured",
        "",
        "Produced by `python scripts/role_scenario_matrix.py`; do not edit by hand. Each cell is the",
        "status code the API answered for that role performing that action as themselves, and every",
        "refusal is checked against PostgreSQL: no row written, and an `auth.denied` row naming the",
        "account and the capability it lacked.",
        "",
        "| role | " + " | ".join(scenarios) + " |",
        "|" + "---|" * (len(scenarios) + 1),
    ]
    for role in roles:
        row = []
        for scenario in scenarios:
            cell = index[(role, scenario)]
            row.append("200" if 200 <= cell["api_status"] < 300 else str(cell["api_status"]))
        lines.append(f"| {role} | " + " | ".join(row) + " |")

    allowed = [c for c in cells if c["expected"] == "allowed"]
    refused = [c for c in cells if c["expected"] == "refused"]
    allowed_wrote = sum(1 for c in allowed if c["rows_after"] > c["rows_before"])
    refused_wrote = sum(1 for c in refused if c["rows_after"] > c["rows_before"])

    lines += [
        "",
        "| measure | count |",
        "|---|---|",
        f"| cells measured | {len(cells)} |",
        f"| roles | {len(roles)} |",
        f"| actions | {len(scenarios)} |",
        f"| allowed | {len(allowed)} |",
        f"| refused | {len(refused)} |",
        f"| allowed cells that wrote their row | {allowed_wrote} |",
        f"| refused cells that wrote a row | {refused_wrote} |",
        "",
        "A refused cell that wrote a row, or an allowed cell that answered 2xx without its row or",
        "without its audit row, fails the suite; the zeros above are read from the same run.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        dump_path = Path(tmp) / "cells.jsonl"
        code = run_suite(dump_path)
        if not dump_path.exists():
            print("the suite wrote no measurements; nothing was rendered", file=sys.stderr)
            return code or 1
        cells = [json.loads(line) for line in dump_path.read_text().splitlines() if line.strip()]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(render(cells))
    print(f"{len(cells)} cells measured -> {OUTPUT.relative_to(ROOT)}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
