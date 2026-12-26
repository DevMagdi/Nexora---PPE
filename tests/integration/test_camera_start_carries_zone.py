"""A console start must carry what the camera was configured with.

Four things were dropped on this path and every one of them is invisible until a client
reads an alert:

- the work zone's name, so every event produced after a start from the screen had an empty
  zone while the same camera restarted by the service named the area correctly;
- the zone gate mode, so a camera set to `off` or `unanchored` came back as `anchored`;
- the hours a restricted zone is armed for, so a zone closed between 03:00 and 03:30 was
  handed to the frame loop with no window at all - which the detector reads as armed round
  the clock - and alerted at 00:22. The service restart passed the window, so the same zone
  was honoured after a reboot and ignored after a click on «تشغيل المصدر»;
- the vest colour a restricted zone authorises, so the whole authorisation layer was off
  after a console start and every entry was stored as a plain restricted entry.

The service-restart path passed all four, which is why nothing failed loudly: the two start
paths disagreed, and only one of them was ever exercised by the demo. The last two are the
same mistake as the first - a Zone built field by field in a second place - so the tests
below are written against what the frame loop does with the zone, not against the keyword.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import update

from app.api.routes import cameras as cameras_route
from app.core.config import settings
from app.core.detector import Detection
from app.core.restricted import RestrictedEntryChecker, restricted_entries
from app.db.models import Camera, CameraZone
from tests.support import log_records

FRAME_WIDTH = 1280
FRAME_HEIGHT = 720
# The instant from the report that found this: 00:22 Cairo, outside a 03:00-03:30 window.
OUTSIDE_THE_WINDOW = datetime(2026, 12, 26, 22, 22, tzinfo=UTC)
# 03:10 Cairo the same night, inside it.
INSIDE_THE_WINDOW = datetime(2026, 12, 27, 1, 10, tzinfo=UTC)


def person_inside_the_zone() -> Detection:
    """One person whose ground point (bottom-centre) falls inside the polygons below."""
    return Detection(
        class_id=0, class_name="Person", confidence=0.86, x1=300, y1=200, x2=500, y2=600
    )


class RecordingManager:
    """Stands in for the camera manager and keeps the call the route made."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.zone_calls: list[tuple] = []
        self.last_error = None

    async def start_camera(
        self, camera_id, source_type, source_uri, enabled_classes=None, **kwargs
    ):
        self.calls.append(
            {
                "camera_id": camera_id,
                "source_type": source_type,
                "source_uri": source_uri,
                "enabled_classes": enabled_classes,
                **kwargs,
            }
        )
        return True

    def set_zones(self, camera_id, zones):
        # The route hands the worker the stored zones after a start; kept apart from the start
        # calls so a test can still count them.
        self.zone_calls.append((camera_id, zones))

    def get_last_error(self, camera_id):
        return None

    def camera_health(self, camera_id):
        return None

    def is_running(self, camera_id):
        return False

    def get_connection_status(self, camera_id):
        return "stopped"

    def set_zone_gate_mode(self, camera_id, mode):
        return True


class RunningManager(RecordingManager):
    """A camera whose worker is already up: the row and the worker must stay as they are."""

    def is_running(self, camera_id):
        return True


@pytest.fixture
def rtsp_policy(monkeypatch):
    monkeypatch.setattr(settings, "ALLOWED_RTSP_PREFIXES", "rtsp://192.168.10.")


async def test_start_passes_the_zone_name_and_the_configured_gate(
    test_client, rtsp_policy, monkeypatch
):
    manager = RecordingManager()
    monkeypatch.setattr(cameras_route, "get_camera_manager", lambda request: manager)

    camera = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "CAM-01",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.20:554/stream1",
            "enabled_classes": ["helmet", "vest"],
        },
    )
    assert camera.status_code == 201, camera.text
    camera_id = camera.json()["id"]

    zone = await test_client.post(
        f"/api/v1/cameras/{camera_id}/zones",
        json={
            "name": "خط التعبئة",
            "kind": "work",
            "polygon": [[0.1, 0.2], [0.9, 0.2], [0.9, 0.95], [0.1, 0.95]],
            "is_enabled": True,
        },
    )
    assert zone.status_code == 201, zone.text

    gate = await test_client.patch(
        f"/api/v1/cameras/{camera_id}/zone-gate", json={"zone_gate_mode": "off"}
    )
    assert gate.status_code == 200, gate.text

    started = await test_client.post(f"/api/v1/cameras/{camera_id}/start")
    assert started.status_code == 200, started.text

    assert len(manager.calls) == 1
    call = manager.calls[0]
    zones = call["zones"]
    assert [z.name for z in zones] == ["خط التعبئة"]
    assert [z.kind for z in zones] == ["work"]
    assert call["zone_gate_mode"] == "off"
    assert call["zone_mode"] == "silent"


async def _started_zones(test_client, monkeypatch, zone_payload):
    """Create a camera and one zone, start it from the console route, and return the zones
    the route handed to the manager - the list the frame loop actually reads."""
    manager = RecordingManager()
    monkeypatch.setattr(cameras_route, "get_camera_manager", lambda request: manager)

    camera = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "CAM-02",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.21:554/stream1",
            "enabled_classes": ["helmet", "vest"],
        },
    )
    assert camera.status_code == 201, camera.text
    camera_id = camera.json()["id"]

    zone = await test_client.post(f"/api/v1/cameras/{camera_id}/zones", json=zone_payload)
    assert zone.status_code == 201, zone.text

    started = await test_client.post(f"/api/v1/cameras/{camera_id}/start")
    assert started.status_code == 200, started.text
    assert len(manager.calls) == 1
    return camera_id, manager.calls[0]["zones"]


async def test_a_restricted_zone_started_from_the_console_stays_disarmed_outside_its_hours(
    test_client, rtsp_policy, monkeypatch
):
    """A restricted zone with hours that exclude now must write nothing after a console start.

    This is the defect as it was seen on a running stack: a zone configured 03:00-03:30 on
    all seven days wrote a critical restricted-zone violation at 00:22 Cairo. The rule in
    ZoneWindow was right and the service restart honoured it; the console start handed the
    worker the same polygon with no window, and no window means armed round the clock.
    """
    camera_id, zones = await _started_zones(
        test_client,
        monkeypatch,
        {
            "name": "منطقة محظورة — نافذة مغلقة",
            "kind": "restricted",
            "polygon": [[0.1, 0.2], [0.9, 0.2], [0.9, 0.95], [0.1, 0.95]],
            "is_enabled": True,
            "window": {
                "mode": "hours",
                "days": [1, 2, 3, 4, 5, 6, 7],
                "start": "03:00",
                "end": "03:30",
            },
        },
    )

    frame = [person_inside_the_zone()]
    # Nothing inside the zone at the disarmed instant, so the frame loop's violation list
    # stays empty: restricted_entries is the only thing that feeds the restricted checker.
    assert (
        restricted_entries(frame, zones, FRAME_WIDTH, FRAME_HEIGHT, moment=OUTSIDE_THE_WINDOW) == []
    )
    # And the alert path itself stays silent through the sustain window, not only the frame.
    checker = RestrictedEntryChecker(cooldown_seconds=60, persist_seconds=8)
    entries = restricted_entries(frame, zones, FRAME_WIDTH, FRAME_HEIGHT, moment=OUTSIDE_THE_WINDOW)
    assert checker.check(camera_id, entries, now=0.0) == []
    assert checker.check(camera_id, entries, now=30.0) == []

    # The control: the same zone and the same person inside the window still alert, so the
    # test cannot be satisfied by handing the worker a zone that never fires.
    armed = restricted_entries(frame, zones, FRAME_WIDTH, FRAME_HEIGHT, moment=INSIDE_THE_WINDOW)
    assert [entry.zone for entry in armed] == ["منطقة محظورة — نافذة مغلقة"]
    # The sustain window has to pass before the alert is written, exactly as in the frame loop.
    assert checker.check(camera_id, armed, now=60.0) == []
    assert [event.violation_type for event in checker.check(camera_id, armed, now=69.0)] == [
        "restricted_zone"
    ]


async def test_a_restricted_zone_started_from_the_console_keeps_its_vest_colour(
    test_client, rtsp_policy, monkeypatch
):
    """The authorisation layer must survive a console start too.

    A zone that names the colour its authorised people wear reports authorised, unauthorised
    or undetermined. Started from the console it was handed over with no colour, which reads
    as "this zone has no authorisation layer", so every entry was stored as a plain
    restricted entry and a person in the wrong colour was never named as unauthorised.
    """
    _camera_id, zones = await _started_zones(
        test_client,
        monkeypatch,
        {
            "name": "مخزن المواد الكيميائية",
            "kind": "restricted",
            "polygon": [[0.1, 0.2], [0.9, 0.2], [0.9, 0.95], [0.1, 0.95]],
            "is_enabled": True,
            "vest_colour": "yellow",
            "vest_tolerance_degrees": 12,
        },
    )

    # No frame supplied, so the colour cannot be read: the honest verdict is undetermined,
    # which is a different violation type from the plain entry. A zone with no colour at all
    # never reaches this type, so this is the authorisation layer being present and speaking.
    entries = restricted_entries(
        [person_inside_the_zone()], zones, FRAME_WIDTH, FRAME_HEIGHT, moment=OUTSIDE_THE_WINDOW
    )
    assert [entry.violation_type for entry in entries] == ["restricted_zone_undetermined"]
    assert entries[0].verdict == "undetermined"


async def test_a_contradictory_drawing_warns_when_the_camera_is_started(
    test_client, rtsp_policy, monkeypatch
):
    """A restricted zone over an ignore zone is the operator's mistake, and they must hear it.

    The warning used to be logged only when a zone was pushed after an edit, so a drawing that
    already contradicted itself when the camera started - or that came back with the service -
    was accepted in silence. The alert still fires; what was missing was the operator being
    told their own drawing disagrees with itself.
    """
    manager = RecordingManager()
    monkeypatch.setattr(cameras_route, "get_camera_manager", lambda request: manager)

    camera = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "CAM-03",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.22:554/stream1",
            "enabled_classes": ["helmet"],
        },
    )
    assert camera.status_code == 201, camera.text
    camera_id = camera.json()["id"]

    for payload in (
        {
            "name": "منطقة محظورة",
            "kind": "restricted",
            "polygon": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
            "is_enabled": True,
        },
        {
            "name": "منطقة تجاهل",
            "kind": "ignore",
            "polygon": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
            "is_enabled": True,
        },
    ):
        created = await test_client.post(f"/api/v1/cameras/{camera_id}/zones", json=payload)
        assert created.status_code == 201, created.text

    # The two creations pushed the zones and warned, correctly. This test is about the start.
    with log_records("app.core.zones") as records:
        started = await test_client.post(f"/api/v1/cameras/{camera_id}/start")
    assert started.status_code == 200, started.text

    messages = [record.getMessage() for record in records]
    assert any(
        "restricted zone منطقة محظورة overlaps ignore zone منطقة تجاهل" in message
        for message in messages
    ), messages


async def test_a_running_camera_keeps_its_row_and_its_worker_when_a_stored_zone_is_unreadable(
    test_client, rtsp_policy, monkeypatch, db_session
):
    """A refused start must not claim a worker was stopped, or started.

    The route used to mark the camera active and commit before it read the zones, so a 422
    about a corrupt zone left a running camera's row saying inactive - the same mismatch the
    500 it replaced produced. The zones are read first now: a start that does not happen writes
    nothing, so a running camera keeps both its row and its worker.
    """
    manager = RunningManager()
    monkeypatch.setattr(cameras_route, "get_camera_manager", lambda request: manager)

    camera = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "CAM-06",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.25:554/stream1",
            "enabled_classes": ["helmet"],
        },
    )
    assert camera.status_code == 201, camera.text
    camera_id = camera.json()["id"]
    zone = await test_client.post(
        f"/api/v1/cameras/{camera_id}/zones",
        json={
            "name": "منطقة محظورة",
            "kind": "restricted",
            "polygon": [[0.1, 0.2], [0.9, 0.2], [0.9, 0.95], [0.1, 0.95]],
            "is_enabled": True,
            "window": {"mode": "hours", "days": [1], "start": "03:00", "end": "03:30"},
        },
    )
    assert zone.status_code == 201, zone.text
    await db_session.execute(
        update(CameraZone)
        .where(CameraZone.id == zone.json()["id"])
        .values(window_end="99:00")
    )
    row = await db_session.get(Camera, camera_id)
    row.is_active = True
    row.last_error = None
    await db_session.commit()

    started = await test_client.post(f"/api/v1/cameras/{camera_id}/start")
    assert started.status_code == 422, started.text

    await db_session.refresh(row)
    assert row.is_active is True
    assert row.last_error is None
    assert manager.calls == []


async def test_a_stored_zone_that_cannot_be_read_answers_422_and_names_it(
    test_client, rtsp_policy, monkeypatch, db_session
):
    """A corrupt zone row is a 422 that names the zone, not a traceback.

    Once the start route began reading the stored window, a window nobody can parse raised
    ValueError inside the request and answered 500 - an answer that tells the operator nothing
    about which zone to fix, at the moment they pressed «تشغيل المصدر». A polygon that cannot be
    read was already a 500 on the same line, so both are answered here: the camera stays stopped,
    the worker is handed nothing, and the message names the row. The zone-edit push path answers
    the same error by keeping the zones it has, which is right for a write that already
    succeeded; a start has nothing to keep, so it refuses instead.
    """
    manager = RecordingManager()
    monkeypatch.setattr(cameras_route, "get_camera_manager", lambda request: manager)

    camera = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "CAM-04",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.23:554/stream1",
            "enabled_classes": ["helmet"],
        },
    )
    assert camera.status_code == 201, camera.text
    camera_id = camera.json()["id"]
    zone = await test_client.post(
        f"/api/v1/cameras/{camera_id}/zones",
        json={
            "name": "منطقة محظورة — نافذة مغلقة",
            "kind": "restricted",
            "polygon": [[0.1, 0.2], [0.9, 0.2], [0.9, 0.95], [0.1, 0.95]],
            "is_enabled": True,
            "window": {"mode": "hours", "days": [1, 2, 3], "start": "03:00", "end": "03:30"},
        },
    )
    assert zone.status_code == 201, zone.text
    zone_id = zone.json()["id"]

    # A row written by an older client, or edited by hand, can hold a clock the parser refuses.
    await db_session.execute(
        update(CameraZone).where(CameraZone.id == zone_id).values(window_start="03:0x")
    )
    await db_session.commit()

    started = await test_client.post(f"/api/v1/cameras/{camera_id}/start")
    assert started.status_code == 422, started.text
    assert f"#{zone_id}" in started.json()["detail"]
    assert manager.calls == []

    row = await db_session.get(Camera, camera_id)
    await db_session.refresh(row)
    assert row.is_active is False
    assert row.last_error and f"#{zone_id}" in row.last_error


async def test_a_stored_polygon_that_cannot_be_read_answers_422_too(
    test_client, rtsp_policy, monkeypatch, db_session
):
    """The same line validates the polygon, so it is covered by the same answer."""
    manager = RecordingManager()
    monkeypatch.setattr(cameras_route, "get_camera_manager", lambda request: manager)

    camera = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "CAM-05",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.24:554/stream1",
            "enabled_classes": ["helmet"],
        },
    )
    assert camera.status_code == 201, camera.text
    camera_id = camera.json()["id"]
    zone = await test_client.post(
        f"/api/v1/cameras/{camera_id}/zones",
        json={
            "name": "خط التعبئة",
            "kind": "work",
            "polygon": [[0.1, 0.2], [0.9, 0.2], [0.9, 0.95]],
            "is_enabled": True,
        },
    )
    assert zone.status_code == 201, zone.text
    zone_id = zone.json()["id"]

    # Two points are not a polygon: normalize_polygon refuses it, and so does the route.
    await db_session.execute(
        update(CameraZone).where(CameraZone.id == zone_id).values(polygon=[[0.1, 0.2], [0.9, 0.2]])
    )
    await db_session.commit()

    started = await test_client.post(f"/api/v1/cameras/{camera_id}/start")
    assert started.status_code == 422, started.text
    assert f"#{zone_id}" in started.json()["detail"]
    assert manager.calls == []
