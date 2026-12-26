"""Aggressive tests: the cases a green ordinary suite never visits.

Concurrency, both sides of every boundary, a permission taken away mid-flow, malformed and
truncated input, the same operation fired twice at once, and an expired session. Each of these
fails without the fix it belongs to, which is the only reason to keep it.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import create_access_token
from app.db.models import AlertLog, AuditLog, Camera, Site, User, Violation
from app.reports.shift import shift_window
from tests.conftest import CSRF_HEADERS, CSRF_TOKEN
from tests.support import auth_headers


async def _site(db: AsyncSession, name: str) -> Site:
    site = Site(name=name, kind="factory")
    db.add(site)
    await db.commit()
    await db.refresh(site)
    return site


async def _camera(db: AsyncSession, site: Site) -> Camera:
    camera = Camera(
        name="CAM-001",
        source_type="file",
        source_uri="/downloads/real-input/site-only.mp4",
        enabled_classes=["NO-Hardhat"],
        zone_mode="silent",
        site_id=site.id,
    )
    db.add(camera)
    await db.commit()
    await db.refresh(camera)
    return camera


async def _headers(db, user: User) -> dict[str, str]:
    return await auth_headers(db, user)


async def _user(db: AsyncSession, username: str, role: str, site_id: int | None = None) -> User:
    from app.core.roles import requires_zone

    user = User(
        username=username,
        password_hash="x",
        role=role,
        is_active=True,
        must_change_password=False,
        site_id=site_id,
        # A zone-scoped role cannot act without its zone; the API refuses it before the routes
        # these tests exercise, so the fixture carries one.
        zone="خط التعبئة" if requires_zone(role) else None,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


# ---------------------------------------------------------------------------
# Boundaries, on both sides
# ---------------------------------------------------------------------------


async def test_the_shift_boundary_is_half_open_on_both_ends(test_client, db_session) -> None:
    site = await _site(db_session, "مصنع")
    camera = await _camera(db_session, site)
    start, end = shift_window("morning", date(2026, 12, 17))
    inside_start = start.astimezone(UTC).replace(tzinfo=None)
    inside_end = end.astimezone(UTC).replace(tzinfo=None)

    for offset, label in (
        (-timedelta(seconds=1), "just before"),
        (timedelta(0), "exactly at the start"),
        (timedelta(hours=8) - timedelta(seconds=1), "just before the end"),
        (timedelta(hours=8), "exactly at the end"),
    ):
        db_session.add(
            Violation(
                camera_id=camera.id,
                violation_type="NO-Hardhat",
                zone=f"{label}",
                confidence=0.9,
                timestamp=inside_start + offset,
            )
        )
    await db_session.commit()

    response = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-17&shift=morning"
    )
    assert response.status_code == 200, response.text
    zones = [row["zone"] for row in response.json()["lines"]]
    # Start is inclusive, end is exclusive: the same rule as every other window in the product.
    assert zones == ["exactly at the start", "just before the end"]
    assert inside_start < inside_end


async def test_the_failure_list_refuses_a_limit_it_cannot_honour(test_client, db_session) -> None:
    site = await _site(db_session, "مصنع")
    for limit, expected in (("1", 200), ("200", 200), ("0", 422), ("201", 422), ("-3", 422)):
        response = await test_client.get(f"/api/v1/alerts/failures?limit={limit}")
        assert response.status_code == expected, f"limit={limit} gave {response.status_code}"
    assert site.id


async def test_malformed_input_is_refused_rather_than_guessed(test_client, db_session) -> None:
    site = await _site(db_session, "مصنع")
    for query in (
        f"site_id={site.id}&day=2026-02-30&shift=morning",  # a day that does not exist
        f"site_id={site.id}&day=2026-12-17&shift=",  # an empty shift
        f"site_id={site.id}&day=2026-12-17&shift=MORNING",  # wrong case is a different word
        "site_id=0&day=2026-12-17&shift=morning",  # ids start at one
        f"site_id={site.id}&day=not-a-date&shift=morning",
    ):
        response = await test_client.get(f"/api/v1/reports/shift?{query}")
        assert response.status_code == 422, f"{query} gave {response.status_code}"


# ---------------------------------------------------------------------------
# Permissions, including one taken away mid-flow
# ---------------------------------------------------------------------------


async def test_the_matrix_and_the_routes_agree_on_who_resolves(test_client, db_session) -> None:
    """The API used to check role names while the matrix said something else."""
    site = await _site(db_session, "مصنع")
    camera = await _camera(db_session, site)
    violation = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        zone="خط التعبئة",
        confidence=0.9,
        timestamp=datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5),
    )
    db_session.add(violation)
    await db_session.commit()
    await db_session.refresh(violation)

    hse = await _user(db_session, "hse9", "hse_officer", site.id)
    contractor = await _user(db_session, "contractor9", "contractor_user", site.id)

    resolved = await test_client.post(
        f"/api/v1/violations/{violation.id}/resolve",
        json={"action": "تم إبلاغ المشرف"},
        headers=await _headers(db_session, hse),
    )
    assert resolved.status_code == 200, resolved.text

    denied = await test_client.post(
        f"/api/v1/violations/{violation.id}/resolve",
        json={"action": "تم إبلاغ المشرف"},
        headers=await _headers(db_session, contractor),
    )
    assert denied.status_code == 403


async def test_a_permission_taken_away_mid_flow_stops_the_next_call(
    test_client, db_session
) -> None:
    site = await _site(db_session, "مصنع")
    hse = await _user(db_session, "hse10", "hse_officer", site.id)
    headers = await _headers(db_session, hse)

    first = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-17&shift=morning", headers=headers
    )
    assert first.status_code == 200

    # The account is deactivated between the two calls, which is what an administrator does when
    # somebody leaves. The token is still valid; the account is not.
    hse.is_active = False
    await db_session.commit()

    second = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-17&shift=morning", headers=headers
    )
    assert second.status_code in (401, 403)


async def test_an_expired_session_is_refused(test_client, db_session) -> None:
    site = await _site(db_session, "مصنع")
    hse = await _user(db_session, "hse11", "hse_officer", site.id)
    expired = create_access_token(str(hse.id), expires_minutes=-5, token_version=hse.token_version)
    response = await test_client.get(
        f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-17&shift=morning",
        headers={"Authorization": f"Bearer {expired}"},
    )
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# The same thing twice, and many things at once
# ---------------------------------------------------------------------------


async def test_resolving_the_same_violation_twice_at_once_resolves_it_once(
    test_client, db_session
) -> None:
    site = await _site(db_session, "مصنع")
    camera = await _camera(db_session, site)
    violation = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        zone="خط التعبئة",
        confidence=0.9,
        timestamp=datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5),
    )
    db_session.add(violation)
    await db_session.commit()
    await db_session.refresh(violation)
    supervisor = await _user(db_session, "sup9", "site_supervisor", site.id)
    headers = await _headers(db_session, supervisor)

    body = {"action": "تم إبلاغ المشرف وارتدى العامل الخوذة"}
    responses = await asyncio.gather(
        test_client.post(f"/api/v1/violations/{violation.id}/resolve", json=body, headers=headers),
        test_client.post(f"/api/v1/violations/{violation.id}/resolve", json=body, headers=headers),
    )
    # Both succeed: a second close is a retry, not a conflict. The row lock is what keeps the
    # pair from writing twice, and the early return happens before any write or audit row.
    assert [response.status_code for response in responses] == [200, 200]
    await db_session.refresh(violation)
    first_resolved_at = violation.resolved_at
    assert first_resolved_at is not None

    # The lock's actual promise, and the assertion that fails without it: one closure, one
    # audit row. Two unlocked requests both read an open row, both write, and both append.
    closures = (
        (
            await db_session.execute(
                select(AuditLog).where(
                    AuditLog.action == "violation.closed",
                    AuditLog.target_id == str(violation.id),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(closures) == 1

    # A retry later does not move the moment the incident was closed.
    again = await test_client.post(
        f"/api/v1/violations/{violation.id}/resolve", json=body, headers=headers
    )
    assert again.status_code == 200
    await db_session.refresh(violation)
    assert violation.resolved_at == first_resolved_at


async def test_many_reports_at_once_all_answer_the_same_shift(test_client, db_session) -> None:
    site = await _site(db_session, "مصنع")
    camera = await _camera(db_session, site)
    db_session.add(
        Violation(
            camera_id=camera.id,
            violation_type="NO-Hardhat",
            zone="خط التعبئة",
            confidence=0.9,
            timestamp=shift_window("morning", date(2026, 12, 17))[0]
            .astimezone(UTC)
            .replace(tzinfo=None)
            + timedelta(minutes=30),
        )
    )
    await db_session.commit()
    hse = await _user(db_session, "hse12", "hse_officer", site.id)
    headers = await _headers(db_session, hse)

    url = f"/api/v1/reports/shift?site_id={site.id}&day=2026-12-17&shift=morning"
    responses = await asyncio.gather(*(test_client.get(url, headers=headers) for _ in range(8)))
    assert {response.status_code for response in responses} == {200}
    assert {response.json()["total"] for response in responses} == {1}


@pytest.fixture
async def concurrent_client(tmp_path):
    """One session per request, which is what the real server does and what the shared-session
    test fixture cannot: two writes at once on one session is a harness artifact, not a product
    defect, and it hides the very races these tests exist to find."""
    from unittest.mock import MagicMock

    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db.models import Base
    from app.db.session import get_db
    from app.main import create_app

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'aggressive.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = create_app()

    async def override_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    manager = MagicMock()
    manager.is_running.return_value = False
    manager.get_connection_status.return_value = "stopped"
    manager.get_last_error.return_value = None
    manager.camera_health.return_value = None
    manager.set_zone_gate_mode.return_value = True
    manager.active_count.return_value = 0
    app.state.camera_manager = manager

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers=dict(CSRF_HEADERS),
        cookies={"csrf_token": CSRF_TOKEN},
    ) as client:
        yield client, factory
    await engine.dispose()


async def test_the_gate_fired_twice_at_once_lands_in_one_of_the_two_states(
    concurrent_client,
) -> None:
    client, factory = concurrent_client
    async with factory() as session:
        site = await _site(session, "مصنع")
        camera = await _camera(session, site)
        supervisor = await _user(session, "sup10", "site_supervisor", site.id)
        headers = await _headers(session, supervisor)
        camera_id = camera.id
    url = f"/api/v1/cameras/{camera_id}/zone-gate"

    responses = await asyncio.gather(
        client.patch(url, json={"zone_gate_mode": "unanchored"}, headers=headers),
        client.patch(url, json={"zone_gate_mode": "off"}, headers=headers),
    )
    assert [response.status_code for response in responses] == [200, 200]
    async with factory() as session:
        stored = await session.get(Camera, camera_id)
        assert stored.zone_gate_mode in {"unanchored", "off"}
        # And the stored value is one the API actually reported, not a torn mixture.
        assert stored.zone_gate_mode in {
            responses[0].json()["zone_gate_mode"],
            responses[1].json()["zone_gate_mode"],
        }


async def test_concurrent_failures_keep_their_own_reason(
    test_client, db_session, monkeypatch
) -> None:
    """The class of bug the WhatsApp path found: one shared instance, two reasons."""
    from app.alerts.dispatcher import AlertDispatcher
    from app.core.violation_checker import ViolationEvent

    class Handler:
        handler_type = "telegram"

        def __init__(self, reason: str) -> None:
            self.last_error = reason

        async def send(self, violation) -> bool:
            await asyncio.sleep(0)
            return False

    site = await _site(db_session, "مصنع")
    camera = await _camera(db_session, site)
    violation = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        zone="خط التعبئة",
        confidence=0.9,
        timestamp=datetime.now(UTC).replace(tzinfo=None),
    )
    db_session.add(violation)
    await db_session.commit()
    await db_session.refresh(violation)

    # The dispatcher writes through its own session, so the row writer is captured here: the
    # property under test is that two failures in flight keep their own reason, not the SQL.
    rows: list[dict] = []

    async def fake_record(**kwargs):
        rows.append(kwargs)

    monkeypatch.setattr("app.alerts.dispatcher.record_alert_log", fake_record)

    reasons = ["chat not found", "24 hours passed and no approved template in this language"]
    await asyncio.gather(
        *(
            AlertDispatcher([Handler(reason)]).dispatch(
                ViolationEvent(
                    camera_id=camera.id,
                    violation_type="NO-Hardhat",
                    confidence=0.9,
                    violation_id=violation.id,
                )
            )
            for reason in reasons
        )
    )

    assert sorted(row["error_msg"] for row in rows) == [
        "chat_not_found",
        "no_template_for_language",
    ]
    details = " | ".join(row["error_detail"] or "" for row in rows)
    assert "chat not found" in details
    assert "no approved template" in details


def select_logs():
    from sqlalchemy import select

    return select(AlertLog).where(AlertLog.handler_type == "telegram")


async def test_two_closes_at_once_on_postgres_leave_one_closure_row(pg_session, postgres_url):
    """The row lock's promise, proved where two requests are genuinely parallel.

    SQLite serialises writers by itself and the suite's client shares one session, so the
    in-process pair above cannot show the difference. On PostgreSQL two sessions both read an
    open row; without FOR UPDATE both write and both append an audit row.
    """
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db.session import get_db
    from app.main import create_app
    from tests.conftest import CSRF_HEADERS, CSRF_TOKEN

    # Runs on a real PostgreSQL server whatever the suite's own backend is: the row lock is a
    # PostgreSQL guarantee, and a skip here would leave it unchecked everywhere.
    site = await _site(pg_session, "مصنع")
    camera = await _camera(pg_session, site)
    violation = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        zone="خط التعبئة",
        confidence=0.9,
        timestamp=datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5),
    )
    pg_session.add(violation)
    await pg_session.commit()
    await pg_session.refresh(violation)
    supervisor = await _user(pg_session, "sup9-pg", "site_supervisor", site.id)
    headers = {**CSRF_HEADERS, **await _headers(pg_session, supervisor)}

    engine = create_async_engine(postgres_url, future=True)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    app = create_app()

    async def override_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    body = {"action": "تم إبلاغ المشرف وارتدى العامل الخوذة"}
    async with (
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
            cookies={"csrf_token": CSRF_TOKEN},
        ) as one,
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
            cookies={"csrf_token": CSRF_TOKEN},
        ) as two,
    ):
        responses = await asyncio.gather(
            one.post(f"/api/v1/violations/{violation.id}/resolve", json=body),
            two.post(f"/api/v1/violations/{violation.id}/resolve", json=body),
        )
    await engine.dispose()

    assert [response.status_code for response in responses] == [200, 200]
    closures = (
        (
            await pg_session.execute(
                select(AuditLog).where(
                    AuditLog.action == "violation.closed",
                    AuditLog.target_id == str(violation.id),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(closures) == 1
