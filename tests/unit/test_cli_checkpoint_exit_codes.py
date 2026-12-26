"""The checkpoint command's exit codes, so monitoring reads the right story.

Exit 1 means the trail is not intact (that is the verifier's meaning, and the verifier now
exits 2 when it cannot verify at all). A missing key is "could not checkpoint", not tampering,
so it must not come out as 1 or as a traceback.
"""

from __future__ import annotations

import sys

from app import cli
from app.db import audit


def test_a_writer_failure_exits_2_without_a_traceback(monkeypatch, capsys):
    """The key rule stays in the writer; the command only makes its failure legible."""

    async def refuse(_db):
        raise ValueError("AUDIT_CHAIN_KEY is not set and no explicit JWT_SECRET was given")

    monkeypatch.setattr(audit, "write_audit_checkpoint", refuse)
    monkeypatch.setattr(sys, "argv", ["app.cli", "audit-checkpoint"])

    assert cli.main() == 2

    captured = capsys.readouterr()
    assert "could not checkpoint" in captured.err
    assert "AUDIT_CHAIN_KEY" in captured.err
    assert "Traceback" not in captured.err
