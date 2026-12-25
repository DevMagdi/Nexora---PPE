"""What a created account's payload carries, and what a missing role means.

Two questions the console asked of the API, answered here so they stay answered: an account
created without a role must get the least privileged one rather than whatever the server finds
convenient, and the payload must name the role in Arabic rather than leaving the screen to
translate a code.
"""

from __future__ import annotations

from app.core.roles import ROLE_LABELS
from app.db.models import Site


async def _site(db) -> Site:
    site = Site(name="مصنع البيانات", kind="factory")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def test_an_account_created_without_a_role_gets_the_least_privileged_one(
    test_client, db_session
):
    site = await _site(db_session)
    created = await test_client.post(
        "/api/v1/auth/users", json={"username": "no.role", "site_id": site.id}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    # "viewer" is a reader, not an administrator and not a machine identity: a client that
    # forgets the field must not be handed a role nobody would choose on purpose.
    assert body["role"] == "viewer"
    assert body["level"] == 20


async def test_an_empty_or_unknown_role_is_refused_rather_than_defaulted(test_client, db_session):
    await _site(db_session)
    for role in ("", "nonsense", "admin"):
        refused = await test_client.post(
            "/api/v1/auth/users", json={"username": f"bad.{role or 'empty'}", "role": role}
        )
        assert refused.status_code == 422, (role, refused.text)
        # The refusal names the catalogue, so the client can see what exists.
        assert "platform_admin" in refused.text


async def test_a_site_role_without_a_site_names_the_role_it_refused(test_client):
    refused = await test_client.post(
        "/api/v1/auth/users", json={"username": "no.site", "role": "viewer"}
    )
    assert refused.status_code == 422
    detail = refused.json()["detail"]
    assert "must be confined to one site" in detail
    # It used to say "contractor" for every site role.
    assert ROLE_LABELS["viewer"] in detail


async def test_the_account_payload_names_the_role_in_arabic(test_client, db_session):
    site = await _site(db_session)
    created = await test_client.post(
        "/api/v1/auth/users", json={"username": "labelled", "site_id": site.id}
    )
    assert created.status_code == 201, created.text
    assert created.json()["role_label_ar"] == ROLE_LABELS["viewer"]

    listed = await test_client.get("/api/v1/auth/users")
    rows = {row["username"]: row for row in listed.json()}
    assert rows["labelled"]["role_label_ar"] == ROLE_LABELS["viewer"]
    # A role change answers with the new role's name, which is what the screen announces.
    changed = await test_client.patch(
        f"/api/v1/auth/users/{created.json()['id']}", json={"role": "auditor"}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["role_label_ar"] == ROLE_LABELS["auditor"]
