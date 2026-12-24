"""Build the URI a camera is actually opened with.

The database row keeps a URI without userinfo plus one encrypted credential value. The
merge happens here, in memory, at open time, so a dump of the table never contains a
password and nothing downstream has to know the credential exists.
"""

from __future__ import annotations

from app.camera.source_security import merge_uri_credentials
from app.db.secret_box import CredentialError, decrypt_credentials


def effective_source_uri(camera) -> str:  # noqa: ANN001 - ORM row or a test double
    """Return the openable URI, with decrypted credentials merged in.

    Raises CredentialError when the stored value cannot be decrypted, so the caller can
    report a clear failure for that camera instead of crashing the process.
    """
    encrypted = getattr(camera, "source_credentials_enc", None)
    if not encrypted:
        return camera.source_uri
    # The value is sealed to this camera's row; another camera's value will not open here.
    username, password = decrypt_credentials(encrypted, camera_id=camera.id)
    return merge_uri_credentials(camera.source_uri, username, password)


__all__ = ["CredentialError", "effective_source_uri"]
