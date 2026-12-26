"""Write the role catalogue the frontend suite is checked against.

The console keeps two copies of the roles because it cannot import roles.py when it runs: the
TypeScript role union, and the capability fallback used when a cached response carries no
capabilities. A comment asking the next person to keep them in step does not fail; this export
plus a test on each side does.

Run it when roles.py changes, as a module so the repository root is importable:

    python -m scripts.export_role_catalogue

tests/unit/test_role_catalogue_drift.py fails until the checked-in export matches the server.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.api.routes.auth import role_catalogue
from app.core.roles import CAPABILITIES, ROLES

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "frontend" / "tests" / "fixtures" / "role-catalogue.json"


PRINT_WIDTH = 100


def _render(value: object, indent: int = 0, prefix_len: int = 0) -> str:
    """JSON as Prettier writes it, so a regeneration does not fail format:check.

    json.dumps(indent=2) puts every array element on its own line; Prettier collapses an array
    of scalars onto one line when it fits inside the configured 100 columns. That difference is
    what broke scripts/ci.sh frontend's format:check after the last regeneration.
    """
    pad = "  " * indent
    if isinstance(value, dict):
        if not value:
            return "{}"
        lines = []
        entries = list(value.items())
        for position, (key, item) in enumerate(entries):
            prefix = f"{'  ' * (indent + 1)}{json.dumps(key, ensure_ascii=False)}: "
            # Prettier measures the printed line, which carries a comma after every element
            # except the last in its container. Without it an inline array at exactly the
            # width stays inline here and breaks format:check at one column over.
            suffix = 0 if position == len(entries) - 1 else 1
            lines.append(f"{prefix}{_render(item, indent + 1, len(prefix) + suffix)}")
        return "{\n" + ",\n".join(lines) + f"\n{pad}}}"
    if isinstance(value, list):
        if not value:
            return "[]"
        if all(not isinstance(item, (dict, list)) for item in value):
            inline = "[" + ", ".join(_render(item) for item in value) + "]"
            # Prettier measures the whole line, including the key before the array; measuring
            # only the array let the auditor list overflow by two columns.
            if prefix_len + len(inline) <= PRINT_WIDTH:
                return inline
        lines = [f"{'  ' * (indent + 1)}{_render(item, indent + 1)}" for item in value]
        return "[\n" + ",\n".join(lines) + f"\n{pad}]"
    return json.dumps(value, ensure_ascii=False)


def payload() -> dict[str, object]:
    """What the server answers for its catalogue, and what it grants each role."""
    return {
        "roles": [role.model_dump() for role in role_catalogue().roles],
        "capabilities": {role: sorted(CAPABILITIES[role]) for role in ROLES},
    }


def main() -> int:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    body = _render(payload()) + "\n"
    TARGET.write_text(body, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
