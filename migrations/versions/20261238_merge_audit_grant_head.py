"""Close the graph to one head once both batches are present.

Revision ID: 20261238mergegrant
Revises: 20261237sitename, 20261236auditgrant

This exists only on the merged tree. The other set inserts 20261236auditgrant above its reopen
chain, after the point my earlier merge revision already closed, so with both sets applied
`alembic heads` reports two heads and `alembic upgrade head` - which the application runs at
startup - refuses to boot. This is a second mergepoint, empty on both sides, that names the head
of each branch.

Two different graph failures matter here. Merging the wrong branch revisions, such as the intermediate ``suppviol`` and ``reopen`` revisions with ``auditgrant``, still leaves two heads. ``alembic heads`` reports both, and ``alembic upgrade head`` refuses with a Multiple head revisions error.

The subtler failure is naming every active head plus a redundant ancestor. In that shape ``alembic heads`` reports exactly one head, but upgrade fails with ``KeyError`` at ``self.heads.remove(from_)`` because the ancestor was already removed when its descendant was visited. That is the dangerous case: a clean-looking head list does not mean the graph upgrades. This mergepoint names exactly the two active heads, not their ancestors.

A merge revision is still the shape that survives either landing order: whichever side arrives
second, head resolves here, and the empty upgrade leaves the schema exactly as the two chains
left it.
"""

from __future__ import annotations

revision = "20261238mergegrant"
down_revision = ("20261237sitename", "20261236auditgrant")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Nothing to do: both chains already describe the schema."""


def downgrade() -> None:
    """Nothing to undo: a merge point is not a change."""
