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


def payload() -> dict[str, object]:
    """What the server answers for its catalogue, and what it grants each role."""
    return {
        "roles": [role.model_dump() for role in role_catalogue().roles],
        "capabilities": {role: sorted(CAPABILITIES[role]) for role in ROLES},
    }


def main() -> int:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(payload(), ensure_ascii=False, indent=2) + "\n"
    TARGET.write_text(body, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
