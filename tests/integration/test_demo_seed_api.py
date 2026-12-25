"""What the demo actually looks like through the API, once the seed has run.

This is the test that answers the original complaint: a fresh installation showed an empty
dashboard. Everything here is asserted against the real routes, the real database session and
the real Arabic report builder, with no detector and no camera in the loop.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.demo import seed_demo
from app.demo.evidence import render_evidence_card
from app.demo.plan import DEMO_SEED_VERSION, DEMO_SITE_NAMES, current_shift

# The demo's clock: the moment of the run, so every screen's window contains the data.
ANCHOR = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)


class _SharedSession:
    """Hand the seed the session the test client is already reading through."""

    def __init__(self, session) -> None:
        self._session = session

    def __call__(self):
        session = self._session

        class _Context:
            async def __aenter__(self):
                return session

            async def __aexit__(self, *_exc) -> bool:
                return False

        return _Context()


@pytest.fixture
async def seeded(db_session, tmp_path, monkeypatch):
    from app.core.config import settings

    frames = tmp_path / "violation_frames"
    monkeypatch.setattr(settings, "FRAMES_DIR", str(frames))
    return await seed_demo(
        anchor=ANCHOR,
        session_factory=_SharedSession(db_session),
        frames_dir=frames,
        app_env="dev",
    )


async def test_the_dashboard_is_not_empty(test_client, seeded):
    response = await test_client.get("/api/v1/dashboard", params={"range": "24h"})
    assert response.status_code == 200
    body = response.json()
    assert body["total_events"] > 0
    assert body["open_events"] > 0
    assert body["resolved_events"] == body["total_events"] - body["open_events"]
    assert body["total_cameras"] == 4
    assert body["sites"] == 2
    assert body["breakdown"], "the rule breakdown is what the pie chart draws"
    assert sum(point["count"] for point in body["series"]) == body["total_events"]
    # The cameras are seeded stopped, and the dashboard says so instead of implying a live feed.
    assert body["running_cameras"] == 0


async def test_the_seven_day_chart_has_a_shape(test_client, seeded):
    response = await test_client.get("/api/v1/dashboard", params={"range": "7d"})
    assert response.status_code == 200
    series = response.json()["series"]
    assert len(series) == 7
    assert sum(point["count"] for point in series) > 40
    # The dashboard buckets by UTC day while the tenant lives in Cairo time, so the rightmost
    # bucket fills only after 02:00 Cairo. Six of seven is the honest shape; an empty chart is
    # what this test exists to catch.
    assert sum(1 for point in series if point["count"] > 0) >= 6


async def test_the_event_list_carries_evidence_the_browser_can_fetch(test_client, seeded):
    response = await test_client.get("/api/v1/violations", params={"page_size": 5})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] > 0
    with_evidence = [item for item in body["items"] if item["frame_url"]]
    assert with_evidence, "the newest rows should carry an evidence card"

    item = with_evidence[0]
    frame = await test_client.get(item["frame_url"])
    assert frame.status_code == 200
    assert frame.headers["content-type"] == "image/jpeg"
    assert frame.content.startswith(b"\xff\xd8")
    # The bytes served are the card this seed draws for that row, not some other picture.
    occurred_at = datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))
    if occurred_at.tzinfo is not None:
        occurred_at = occurred_at.astimezone(UTC).replace(tzinfo=None)
    cameras = (await test_client.get("/api/v1/cameras")).json()
    position = [camera["id"] for camera in cameras].index(item["camera_id"]) + 1
    expected = render_evidence_card(
        # The card names the camera's position in the dataset, not its database id.
        camera_label=f"camera {position}",
        rule=item["violation_type"],
        occurred_at=occurred_at,
        seed_version=DEMO_SEED_VERSION,
    )
    assert frame.content == expected


async def test_the_csv_export_says_what_the_rows_are(test_client, seeded):
    """The export has no camera name and no site, so the marker rides on the frame path."""
    response = await test_client.get("/api/v1/violations/export")
    assert response.status_code == 200
    text = response.text
    header = text.splitlines()[0]
    # The closure columns are here on purpose: a sheet that says "resolved" with no name and
    # no action is the record the lifecycle exists to stop being possible.
    assert header == (
        "id,camera_id,violation_type,zone,confidence,timestamp,severity,status,due_at,overdue,"
        "acknowledged_at,acknowledged_by,owner,responsible_role,escalated_at,escalated_to_role,"
        "resolved_at,closed_by,action_taken,closure_evidence,frame_path"
    )
    assert "demo_" in text


async def test_the_shift_report_the_operator_will_open_has_something_in_it(test_client, seeded):
    site_id = await _site_id(test_client, DEMO_SITE_NAMES[0])
    shift_key, day = current_shift(ANCHOR)
    response = await test_client.get(
        "/api/v1/reports/shift",
        params={"site_id": site_id, "day": day.isoformat(), "shift": shift_key},
    )
    assert response.status_code == 200
    report = response.json()
    assert report["total"] > 0
    assert report["lines"]
    assert report["by_rule"]
    assert report["site"] == DEMO_SITE_NAMES[0]
    assert DEMO_SITE_NAMES[0] in report["text"]
    # The report says what it cannot do, in the same breath as what it counted.
    assert "لا يتعرّف على هوية الأشخاص" in report["text"]
    assert report["coverage"], "a report that lists only what was caught is the one nobody trusts"
    # The report the operator opens first holds both: violations, and a camera that could not
    # see during the same shift. A note that lands in another shift is a note nobody reads.
    notes = [note for row in report["coverage"] for note in row["notes"]]
    assert any("لا يصل فيديو" in note for note in notes), notes


async def test_the_store_report_admits_its_stream_is_too_small(test_client, seeded):
    """The second site's admission is the resolution warning, and it is inside the shift."""
    site_id = await _site_id(test_client, DEMO_SITE_NAMES[1])
    shift_key, day = current_shift(ANCHOR)
    response = await test_client.get(
        "/api/v1/reports/shift",
        params={"site_id": site_id, "day": day.isoformat(), "shift": shift_key},
    )
    assert response.status_code == 200
    notes = [note for row in response.json()["coverage"] for note in row["notes"]]
    assert any("960×540" in note for note in notes), notes


async def test_the_camera_health_feed_has_something_to_read(test_client, seeded):
    response = await test_client.get("/api/v1/camera-health/events")
    assert response.status_code == 200
    events = response.json()["events"]
    assert events
    assert {event["kind"] for event in events} & {"low_resolution", "stream_lost", "view_changed"}
    assert all(event["camera_name"] for event in events)


async def test_the_sites_screen_names_a_demo_tenant(test_client, seeded):
    response = await test_client.get("/api/v1/sites")
    assert response.status_code == 200
    sites = response.json()
    assert {site["name"] for site in sites} == set(DEMO_SITE_NAMES)
    assert all("بيانات تجريبية" in site["location"] for site in sites)


async def _site_id(client, name: str) -> int:
    sites = (await client.get("/api/v1/sites")).json()
    return next(site["id"] for site in sites if site["name"] == name)
