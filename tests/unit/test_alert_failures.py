"""A failed alert must reach a person, with the reason the handler gave.

Nothing read alert_log before this, so a supervisor whose phone received nothing saw a calm
screen and had no way to learn the channel was broken.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AlertLog, Camera, Site, User, Violation


class FailingHandler:
    handler_type = "whatsapp"

    def __init__(self, reason: str | None) -> None:
        self.last_error = reason

    async def send(self, violation) -> bool:
        return False


class RaisingHandler:
    handler_type = "telegram"
    last_error = "chat not found"

    async def send(self, violation) -> bool:
        raise RuntimeError("boom")


@pytest.fixture
def captured(monkeypatch):
    rows: list[dict] = []

    async def fake_record(**kwargs):
        rows.append(kwargs)

    monkeypatch.setattr("app.alerts.dispatcher.record_alert_log", fake_record)
    return rows


async def test_the_log_row_carries_the_handlers_own_reason(captured):
    from app.alerts.dispatcher import AlertDispatcher
    from app.core.violation_checker import ViolationEvent

    event = ViolationEvent(camera_id=1, violation_type="NO-Hardhat", confidence=0.9)
    await AlertDispatcher([FailingHandler("24 hours passed and no approved template")]).dispatch(
        event
    )

    assert captured[0]["success"] is False
    # A code the screen can translate, and the handler's own sentence kept beside it.
    assert captured[0]["error_msg"] == "no_template_for_language"
    assert captured[0]["error_detail"] == "24 hours passed and no approved template"


async def test_a_handler_with_no_reason_still_writes_something_a_person_can_read(captured):
    from app.alerts.dispatcher import AlertDispatcher
    from app.core.violation_checker import ViolationEvent

    event = ViolationEvent(camera_id=1, violation_type="NO-Hardhat", confidence=0.9)
    await AlertDispatcher([FailingHandler(None)]).dispatch(event)
    assert captured[0]["error_msg"] == "handler_failed"
    assert captured[0]["error_detail"] is None


async def test_a_raised_exception_keeps_both_the_class_and_the_reason(captured):
    from app.alerts.dispatcher import AlertDispatcher
    from app.core.violation_checker import ViolationEvent

    event = ViolationEvent(camera_id=1, violation_type="NO-Hardhat", confidence=0.9)
    await AlertDispatcher([RaisingHandler()]).dispatch(event)
    assert captured[0]["error_msg"] == "handler_raised"
    assert "RuntimeError" in captured[0]["error_detail"]
    assert "chat not found" in captured[0]["error_detail"]


async def _fixture_rows(
    db_session: AsyncSession, site_name: str = "مصنع"
) -> tuple[Camera, Violation]:
    site = Site(name=site_name, kind="factory")
    db_session.add(site)
    await db_session.commit()
    await db_session.refresh(site)
    camera = Camera(
        name="CAM-001",
        source_type="file",
        source_uri="/downloads/real-input/site-only.mp4",
        enabled_classes=["NO-Hardhat"],
        zone_mode="silent",
        site_id=site.id,
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    violation = Violation(
        camera_id=camera.id,
        violation_type="NO-Hardhat",
        zone="خط التعبئة",
        confidence=0.9,
        timestamp=datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=2),
    )
    db_session.add(violation)
    await db_session.commit()
    await db_session.refresh(violation)
    return camera, violation


async def test_the_api_lists_failures_with_their_reason_and_counts_them(
    test_client, db_session
) -> None:
    _camera, violation = await _fixture_rows(db_session)
    now = datetime.now(UTC).replace(tzinfo=None)
    db_session.add_all(
        [
            AlertLog(
                violation_id=violation.id,
                handler_type="whatsapp",
                success=False,
                error_msg="no_template_for_language",
                error_detail="24 hours passed and no approved template",
                sent_at=now - timedelta(hours=1),
            ),
            AlertLog(
                violation_id=violation.id,
                handler_type="telegram",
                success=False,
                error_msg="chat_not_found",
                error_detail="chat not found",
                sent_at=now - timedelta(days=3),
            ),
            # A successful send is not a failure and must not appear.
            AlertLog(
                violation_id=violation.id,
                handler_type="email",
                success=True,
                error_msg=None,
                sent_at=now - timedelta(minutes=5),
            ),
        ]
    )
    await db_session.commit()

    response = await test_client.get("/api/v1/alerts/failures")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["last_7_days"] == 2
    assert body["previous_7_days"] == 0
    assert [row["code"] for row in body["recent"]] == [
        "no_template_for_language",
        "chat_not_found",
    ]
    assert body["recent"][0]["detail"] == "24 hours passed and no approved template"
    assert body["recent"][0]["camera"] == "CAM-001"
    assert body["by_handler"] == {"whatsapp": 1, "telegram": 1}


async def test_a_confined_account_sees_only_its_own_sites_failures(test_client, db_session) -> None:
    from tests.support import session_token

    _camera, violation = await _fixture_rows(db_session, "مصنعي")
    other_camera, other_violation = await _fixture_rows(db_session, "مصنع آخر")
    now = datetime.now(UTC).replace(tzinfo=None)
    db_session.add_all(
        [
            AlertLog(
                violation_id=violation.id,
                handler_type="telegram",
                success=False,
                error_msg="handler_failed",
                error_detail="mine",
                sent_at=now,
            ),
            AlertLog(
                violation_id=other_violation.id,
                handler_type="telegram",
                success=False,
                error_msg="handler_failed",
                error_detail="theirs",
                sent_at=now,
            ),
            # No violation: the alert was lost before one existed. It names no site, so it
            # discloses nothing about another site - and it is exactly what this officer must
            # see, because it says an alert reached nobody.
            AlertLog(
                violation_id=None,
                handler_type="telegram",
                success=False,
                error_msg="alert_queue_full",
                error_detail="Alert queue full; dispatch dropped",
                sent_at=now - timedelta(minutes=30),
            ),
            AlertLog(
                violation_id=None,
                handler_type="whatsapp",
                success=False,
                error_msg="violation_not_saved",
                error_detail="Failed to persist violation row",
                sent_at=now - timedelta(minutes=20),
            ),
        ]
    )
    await db_session.commit()

    site_id = _camera.site_id
    confined = User(
        username="hse",
        password_hash="x",
        # view_alert_failures is what this screen asks for; the safety manager carries it and
        # the officer does not.
        role="hse_manager",
        is_active=True,
        must_change_password=False,
        site_id=site_id,
    )
    db_session.add(confined)
    await db_session.commit()
    await db_session.refresh(confined)
    headers = {"Authorization": f"Bearer {await session_token(db_session, confined)}"}

    response = await test_client.get("/api/v1/alerts/failures", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    codes = [row["code"] for row in body["recent"]]
    # Its own site's failure, plus the two that carry no site at all. Never the other site's.
    assert codes == ["handler_failed", "violation_not_saved", "alert_queue_full"]
    assert body["unattributed_count"] == 2


def test_every_code_the_handlers_can_emit_has_a_name_and_never_falls_back():
    """A new Meta code must not reach the column as a bare string."""
    from app.alerts.reasons import REASON_CODES

    # The four added for the WhatsApp path, plus the ten that were there.
    assert set(REASON_CODES) >= {
        "no_template_for_language",
        "outside_service_window",
        "auth_failed",
        "rate_limited",
        "network_error",
        "not_configured",
        "template_mismatch",
        "template_paused",
        "recipient_unreachable",
        "account_restricted",
        "handler_raised",
        "handler_failed",
    }
    # Every code is a snake_case token: no spaces, no punctuation, nothing that could be a
    # sentence a person would read as the reason.
    for code in REASON_CODES:
        assert code == code.casefold()
        assert code.replace("_", "").isalnum()


async def test_the_handlers_own_code_wins_and_an_invented_one_is_refused(captured):
    """The contract with the WhatsApp path: last_error_code is the code, last_error is the detail."""
    from app.alerts.dispatcher import AlertDispatcher
    from app.core.violation_checker import ViolationEvent

    class WithCode:
        handler_type = "whatsapp"

        def __init__(self, code: str) -> None:
            self.last_error_code = code
            self.last_error_detail = (
                "WhatsApp refused the message: template paused (template site_alert; code 132015)"
            )
            self.last_error = self.last_error_detail

        async def send(self, violation) -> bool:
            return False

    event = ViolationEvent(camera_id=1, violation_type="NO-Hardhat", confidence=0.9)

    await AlertDispatcher([WithCode("template_paused")]).dispatch(event)
    assert captured[0]["error_msg"] == "template_paused"
    assert captured[0]["error_detail"].startswith("WhatsApp refused the message")

    # A code the product has never heard of does not reach the column: it becomes the honest
    # unknown, and the handler's sentence is still kept.
    await AlertDispatcher([WithCode("meta_9000")]).dispatch(event)
    # The invented code never reaches the column. The detail is classified instead, and a paused
    # template is still recognised as a paused template.
    assert captured[1]["error_msg"] == "template_paused"
    assert "meta_9000" not in (captured[1]["error_msg"] or "")


async def test_the_list_is_the_window_the_header_counts(test_client, db_session) -> None:
    """A header saying "2 in the last 7 days" over a list of older rows is a screen that lies."""
    _camera, violation = await _fixture_rows(db_session)
    now = datetime.now(UTC).replace(tzinfo=None)
    db_session.add_all(
        [
            AlertLog(
                violation_id=violation.id,
                handler_type="telegram",
                success=False,
                error_msg="chat_not_found",
                error_detail="chat not found",
                sent_at=now - timedelta(days=9),
            )
        ]
    )
    await db_session.commit()

    response = await test_client.get("/api/v1/alerts/failures")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["last_7_days"] == 0
    assert body["recent"] == []
    assert body["by_handler"] == {}


async def test_the_per_channel_counts_cover_the_window_not_the_page(
    test_client, db_session
) -> None:
    """Above the limit, a page-scoped count would under-report what the header claims."""
    _camera, violation = await _fixture_rows(db_session)
    now = datetime.now(UTC).replace(tzinfo=None)
    db_session.add_all(
        [
            AlertLog(
                violation_id=violation.id,
                handler_type="telegram",
                success=False,
                error_msg="chat_not_found",
                error_detail="chat not found",
                sent_at=now - timedelta(minutes=i),
            )
            for i in range(5)
        ]
    )
    await db_session.commit()

    response = await test_client.get("/api/v1/alerts/failures", params={"limit": 2})
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["recent"]) == 2
    assert body["by_handler"] == {"telegram": 5}


def test_every_handler_type_the_code_can_emit_has_an_arabic_name():
    """The screen renders the name the backend sends; an unnamed type is a Latin key on it.

    The fixture-driven version of this test passed while three of seven types had no name, so
    this one reads the types out of the source instead of listing the ones a fixture happens to
    use: every `handler_type = "..."` and every `handler_type="..."` written into alert_log.
    """
    import re
    from pathlib import Path

    from app.alerts.channels import CHANNEL_LABELS

    repo = Path(__file__).resolve().parents[2]
    emitted: set[str] = set()
    for path in list((repo / "app").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        emitted.update(re.findall(r'handler_type\s*=\s*"([a-z_]+)"', text))

    # "queue" is not written any more: an alert is a row in alert_outbox now, not an item in a
    # bounded queue. The name stays so the rows an installation already holds still render.
    assert {"telegram", "whatsapp", "email", "webhook", "slack", "db"} <= emitted
    missing = sorted(name for name in emitted if name not in CHANNEL_LABELS)
    assert missing == [], f"handler types with no Arabic name: {missing}"
    assert len({CHANNEL_LABELS[name] for name in emitted}) == len(emitted)


async def test_every_row_carries_the_name_of_its_handler(test_client, db_session) -> None:
    _camera, violation = await _fixture_rows(db_session)
    now = datetime.now(UTC).replace(tzinfo=None)
    db_session.add_all(
        [
            AlertLog(
                violation_id=violation.id,
                handler_type="slack",
                success=False,
                error_msg="handler_failed",
                error_detail="slack said no",
                sent_at=now - timedelta(minutes=3),
            ),
            AlertLog(
                violation_id=None,
                handler_type="db",
                success=False,
                error_msg="violation_not_saved",
                error_detail="Failed to persist violation row",
                sent_at=now - timedelta(minutes=2),
            ),
        ]
    )
    await db_session.commit()

    response = await test_client.get("/api/v1/alerts/failures")
    assert response.status_code == 200, response.text
    rows = {row["handler_type"]: row for row in response.json()["recent"]}
    # A Slack failure and a database failure are named, not left as "slack" and "db".
    assert rows["slack"]["channel"] == "سلاك"
    assert rows["db"]["channel"] == "قاعدة البيانات"


async def test_the_unattributed_count_covers_the_window_not_the_page(
    test_client, db_session
) -> None:
    _camera, violation = await _fixture_rows(db_session)
    now = datetime.now(UTC).replace(tzinfo=None)
    db_session.add_all(
        [
            AlertLog(
                violation_id=None,
                handler_type="queue",
                success=False,
                error_msg="alert_queue_full",
                error_detail="Alert queue full; dispatch dropped",
                sent_at=now - timedelta(days=2),
            ),
            AlertLog(
                violation_id=violation.id,
                handler_type="telegram",
                success=False,
                error_msg="chat_not_found",
                error_detail="chat not found",
                sent_at=now - timedelta(minutes=1),
            ),
        ]
    )
    await db_session.commit()

    response = await test_client.get("/api/v1/alerts/failures", params={"limit": 1})
    assert response.status_code == 200, response.text
    body = response.json()
    # The page starts below the unattributed row, and the note that explains those rows is
    # still there because the count is the window's.
    assert [row["handler_type"] for row in body["recent"]] == ["telegram"]
    assert body["unattributed_count"] == 1
