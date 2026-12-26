#!/usr/bin/env python3
"""Walk the audit trail and report the first row that does not verify.

    python scripts/verify_audit_chain.py

Exits 0 when the trail is intact, 1 when it is not, and prints the row id and the reason so
the answer is something to act on rather than "the trail is wrong".
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# Run as documented: `python scripts/verify_audit_chain.py` from the repository root. Python
# puts the script's own directory on sys.path, not the working directory, so the package was
# not importable without PYTHONPATH=. - an import error from the tool whose job is to report
# whether the trail is intact.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.audit import verify_audit_chain
from app.db.session import AsyncSessionLocal


async def main() -> int:
    async with AsyncSessionLocal() as session:
        ok, bad_id, reason, unsealed = await verify_audit_chain(session)
    if ok:
        # A legacy prefix is not a failure. Rows written before the chain existed cannot carry
        # a seal, and every removed seal now comes back as ok=False, so ok with unsealed>0 can
        # only mean that prefix. Exiting non-zero here would fire on every upgraded install
        # forever and teach whoever reads the exit code to ignore it.
        print(f"audit chain: {reason}")
        if unsealed:
            print(f"legacy unsealed rows: {unsealed} (before the first seal; not a break)")
        return 0
    print(f"audit chain: BROKEN at row {bad_id}: {reason}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
