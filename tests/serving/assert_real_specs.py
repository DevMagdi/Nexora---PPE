"""Fail the serving stage unless the real-API specs actually ran and passed.

A browser run that skips the specs which talk to the backend proves less than it looks: that is
exactly how this project shipped a green "deployed" job that never started the app. So the
stage reads the JSON report it just produced and checks, title by title, that every spec in the
real-API files ran (no `skipped`), passed, and that at least one of them did.

    python tests/serving/assert_real_specs.py frontend/test-results/browser-results.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# The specs that drive the served application instead of a mocked API, and how many of each
# have to pass. The count is the floor: deleting a spec must fail the stage instead of making a
# smaller green run look the same.
REAL_SPEC_FILES = {"users-real.spec.ts": 8, "users-catalogue.spec.ts": 2}


def _specs(node: dict, inherited_file: str | None = None, out: list | None = None) -> list:
    """Collect (file, spec) pairs from Playwright's nested suite tree."""
    out = [] if out is None else out
    file_name = node.get("file") or inherited_file
    for spec in node.get("specs", []) or []:
        out.append((file_name or spec.get("file"), spec))
    for child in node.get("suites", []) or []:
        _specs(child, file_name, out)
    return out


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: assert_real_specs.py <playwright-json-report>", file=sys.stderr)
        return 2
    report_path = Path(sys.argv[1])
    if not report_path.is_file():
        print(f"no browser report at {report_path}: the suite did not run", file=sys.stderr)
        return 1
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"{report_path} is not JSON: {exc}", file=sys.stderr)
        return 1

    collected: list[tuple[str, dict]] = []
    for suite in report.get("suites", []) or []:
        _specs(suite, None, collected)

    failures: list[str] = []
    passed = 0
    seen_files: set[str] = set()
    passed_per_file: dict[str, int] = {}

    for file_name, spec in collected:
        base = Path(file_name or "").name
        if base not in REAL_SPEC_FILES:
            continue
        seen_files.add(base)
        title = spec.get("title", "<untitled>")
        tests = spec.get("tests", []) or []
        if not tests:
            failures.append(f"{base}: {title}: no test result")
            continue
        for test in tests:
            status = test.get("status")
            results = test.get("results", []) or []
            last = results[-1].get("status") if results else None
            if status == "skipped" or last == "skipped":
                failures.append(f"{base}: {title}: skipped")
            elif status == "expected" and last == "passed":
                passed += 1
                passed_per_file[base] = passed_per_file.get(base, 0) + 1
                print(f"passed  {base}: {title}")
            else:
                failures.append(f"{base}: {title}: {status}/{last}")

    for expected, minimum in REAL_SPEC_FILES.items():
        if expected not in seen_files:
            failures.append(f"{expected}: not in the report (the file did not run)")
            continue
        got = passed_per_file.get(expected, 0)
        if got < minimum:
            failures.append(f"{expected}: {got} passed, expected at least {minimum}")

    stats = report.get("stats", {}) or {}
    print(
        f"real-API specs: {passed} passed, "
        f"report totals: expected={stats.get('expected', '?')} "
        f"skipped={stats.get('skipped', '?')} unexpected={stats.get('unexpected', '?')} "
        f"flaky={stats.get('flaky', '?')}"
    )

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1
    if passed == 0:
        print("no real-API spec passed: a run that skips them proves nothing", file=sys.stderr)
        return 1
    if stats.get("skipped"):
        print(
            f"{stats['skipped']} test(s) in this run were skipped; the serving stage runs only "
            "specs that have to execute",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
