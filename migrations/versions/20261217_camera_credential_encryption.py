"""Move camera credentials out of the URI and encrypt them at rest.

Revision ID: 20261217camcred
Revises: 20261216scope

Until now a camera password lived in clear inside `cameras.source_uri`, so a database
dump or a copy of the database file handed the credentials over. This migration adds the
encrypted column and moves every existing credential into it, rewriting each affected
`source_uri` without userinfo.

It refuses to run when the key is missing rather than dropping a password it cannot
protect: an operator who sees this error sets CAMERA_CREDENTIAL_KEY and upgrades again.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261217camcred"
down_revision = "20261216scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("cameras") as batch:
        batch.add_column(sa.Column("source_credentials_enc", sa.Text(), nullable=True))

    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, source_uri FROM cameras WHERE source_uri LIKE '%@%'")
    ).fetchall()
    if not rows:
        return

    from app.camera.source_security import split_uri_credentials
    from app.db.secret_box import encrypt_credentials

    for camera_id, uri in rows:
        clean, username, password = split_uri_credentials(uri)
        if not username and not password:
            continue
        encrypted = encrypt_credentials(username, password, camera_id=camera_id)
        bind.execute(
            sa.text(
                "UPDATE cameras SET source_uri = :uri, source_credentials_enc = :enc WHERE id = :id"
            ),
            {"uri": clean, "enc": encrypted, "id": camera_id},
        )


def downgrade() -> None:
    # Credentials are not written back into the URI: that is the exposure this
    # migration removed. Dropping the column loses them, which an operator must do
    # deliberately by re-entering the passwords.
    with op.batch_alter_table("cameras") as batch:
        batch.drop_column("source_credentials_enc")
