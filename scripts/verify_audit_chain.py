#!/usr/bin/env python3
"""Walk the audit trail and report the first row that does not verify.

    python scripts/verify_audit_chain.py

Exits 0 when the trail is intact, 1 when it is not, and prints the row id and the reason so
the answer is something to act on rather than "the trail is wrong".
"""

from __future__ import annotations

import asyncio
import sys

from app.db.audit import verify_audit_chain
from app.db.session import AsyncSessionLocal


async def main() -> int:
    async with AsyncSessionLocal() as session:
        ok, bad_id, reason, unsealed = await verify_audit_chain(session)
    if ok and not unsealed:
        print(f"audit chain: {reason}")
        return 0
    if ok:
        # The chain is intact but the trail is not fully sealed: an install that has not run
        # scripts/audit_insert_only.sql can still remove a seal. Not a clean verdict.
        print(f"audit chain: NOT FULLY SEALED - {reason}", file=sys.stderr)
        return 1
    print(f"audit chain: BROKEN at row {bad_id}: {reason}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
