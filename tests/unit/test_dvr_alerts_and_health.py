"""DVR channels, Arabic alerts and camera health, as behaviour rather than as claims."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import cv2
import numpy as np
import pytest

from app.alerts.arabic import format_drift, format_site_time, render_violation_message
from app.camera.clock_probe import drift_seconds, parse_rtsp_date
from app.camera.dvr import (
    build_dvr_uri,
    detect_stream_profile,
    dvr_fields_match,
    dvr_path,
    read_dvr_uri,
)
from app.camera.health import HealthTracker
from app.camera.view_guard import (
    change_fraction,
    decode_reference,
    encode_reference,
    is_view_changed,
)
from app.core.config import settings
from app.core.detector import Detection
from app.core.violation_checker import ViolationChecker

# ---------------------------------------------------------------------------
# DVR channels
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("vendor", "channel", "profile", "expected"),
    [
        ("hikvision", 1, "main", "/Streaming/Channels/101"),
        ("hikvision", 1, "sub", "/Streaming/Channels/102"),
        ("hikvision", 12, "main", "/Streaming/Channels/1201"),
        ("dahua", 4, "main", "/cam/realmonitor?channel=4&subtype=0"),
        ("dahua", 4, "sub", "/cam/realmonitor?channel=4&subtype=1"),
        ("uniview", 3, "main", "/media/video5"),
        ("uniview", 3, "sub", "/media/video6"),
    ],
)
def test_each_vendor_has_its_own_main_and_substream_path(vendor, channel, profile, expected):
    assert dvr_path(vendor, channel, profile) == expected


def test_the_url_is_built_without_credentials_and_with_the_default_port():
    assert build_dvr_uri("hikvision", "192.168.10.40", None, 1, "main") == (
        "rtsp://192.168.10.40:554/Streaming/Channels/101"
    )
    assert "@" not in build_dvr_uri("dahua", "192.168.10.40", 8554, 2, "main")


@pytest.mark.parametrize("channel", [0, 65, -1])
def test_a_channel_outside_the_dvr_range_is_refused(channel):
    with pytest.raises(ValueError):
        dvr_path("hikvision", channel, "main")


def test_an_address_is_a_host_not_a_url():
    with pytest.raises(ValueError):
        build_dvr_uri("hikvision", "rtsp://192.168.10.40", None, 1, "main")


def test_a_substream_url_cannot_be_presented_as_the_main_stream():
    substream = build_dvr_uri("hikvision", "192.168.10.40", None, 1, "sub")
    assert dvr_fields_match(substream, "hikvision", 1, "main") is False
    assert dvr_fields_match(substream, "hikvision", 1, "sub") is True


def test_an_existing_camera_url_can_be_read_back_to_its_channel_and_profile():
    channel = read_dvr_uri("rtsp://192.168.10.40:554/Streaming/Channels/302")
    assert channel is not None and channel.channel == 3 and channel.profile == "sub"
    assert detect_stream_profile("rtsp://192.168.10.40:554/Streaming/Channels/102") == "sub"
    assert detect_stream_profile("rtsp://192.168.10.40:554/live") is None


# ---------------------------------------------------------------------------
# Arabic alert text
# ---------------------------------------------------------------------------


def test_the_alert_names_the_site_camera_zone_type_and_time_in_arabic():
    message = render_violation_message(
        violation_type="NO-Hardhat",
        camera_name="بوابة خط الإنتاج",
        site_name="مصنع النور",
        zone="خط التعبئة",
        occurred_at=datetime(2026, 12, 17, 10, 34, tzinfo=UTC),
        confidence=0.87,
        violation_id=41,
    )
    assert "بدون خوذة سلامة" in message
    assert "مصنع النور" in message and "بوابة خط الإنتاج" in message
    assert "خط التعبئة" in message
    # 10:34 UTC is 12:34 in Cairo in December.
    assert "12:34 م" in message
    assert "87%" in message and "41" in message


def test_a_missing_site_or_zone_does_not_produce_an_empty_label():
    message = render_violation_message(
        violation_type="NO-Gloves",
        camera_name="كاميرا 4",
        site_name=None,
        zone=None,
        occurred_at=datetime(2026, 12, 17, 6, 5, tzinfo=UTC),
    )
    assert "المصنع:" not in message and "المنطقة:" not in message
    # Cairo is UTC+2 in December, so 06:05 UTC is 08:05 on site.
    assert "8:05 ص" in format_site_time(datetime(2026, 12, 17, 6, 5, tzinfo=UTC))


def test_clock_drift_is_stated_with_its_size_and_direction():
    assert "متأخرة" in format_drift(-185)
    assert "3 دقائق" in format_drift(-185)
    assert "متقدمة" in format_drift(95)


# ---------------------------------------------------------------------------
# One incident is one alert
# ---------------------------------------------------------------------------


def test_a_continuous_violation_alerts_once_then_rearms_after_it_clears(monkeypatch):
    now = [100.0]
    monkeypatch.setattr("app.core.violation_checker.time.monotonic", lambda: now[0])
    checker = ViolationChecker(cooldown_seconds=1, persist_seconds=8, rearm_seconds=120)
    bad = Detection(0, "NO-Hardhat", 0.9, 1, 1, 20, 20)

    assert checker.check(1, [bad], ["helmet"]) == []
    now[0] += 8
    assert len(checker.check(1, [bad], ["helmet"])) == 1

    # Twenty minutes of the same person still in the wrong place: no second alert.
    for _ in range(60):
        now[0] += 20
        assert checker.check(1, [bad], ["helmet"]) == []

    # The area clears for two minutes, then the violation returns: that is a new incident.
    now[0] += 1
    checker.check(1, [], ["helmet"])
    now[0] += 121
    checker.check(1, [], ["helmet"])
    now[0] += 1
    checker.check(1, [bad], ["helmet"])
    now[0] += 8
    assert len(checker.check(1, [bad], ["helmet"])) == 1


def test_the_zone_travels_with_the_violation(monkeypatch):
    now = [100.0]
    monkeypatch.setattr("app.core.violation_checker.time.monotonic", lambda: now[0])
    checker = ViolationChecker(persist_seconds=1)
    bad = Detection(0, "NO-Hardhat", 0.9, 1, 1, 20, 20)
    bad.zone = "خط التعبئة"
    checker.check(1, [bad], ["helmet"])
    now[0] += 2
    events = checker.check(1, [bad], ["helmet"])
    assert events and events[0].zone == "خط التعبئة"


# ---------------------------------------------------------------------------
# Camera health
# ---------------------------------------------------------------------------


def make_tracker() -> HealthTracker:
    return HealthTracker(1, stale_seconds=20, min_width=960, min_height=540, drift_warn_seconds=60)


def test_a_camera_that_stops_delivering_is_reported_once_and_again_when_it_returns():
    tracker = make_tracker()
    assert tracker.note_frame(0.0, 1920, 1080) == []
    assert tracker.check(10.0) == []
    lost = tracker.check(30.0)
    assert len(lost) == 1 and lost[0].kind == "stream_lost" and lost[0].severity == "critical"
    assert tracker.state(30.0) == "blind"
    # Still silent: no second alert for the same outage.
    assert tracker.check(90.0) == []
    restored = tracker.note_frame(120.0, 1920, 1080)
    assert len(restored) == 1 and restored[0].kind == "stream_restored"
    assert tracker.state(120.0) == "ok"


def test_a_small_stream_is_named_as_the_substream_problem_it_is():
    tracker = make_tracker()
    events = tracker.note_frame(0.0, 640, 360)
    assert len(events) == 1 and events[0].kind == "low_resolution"
    assert "640×360" in events[0].message and "البث الرئيسي" in events[0].message
    assert tracker.state(0.0) == "degraded"
    # The same resolution is not announced again every frame.
    assert tracker.note_frame(1.0, 640, 360) == []
    # A main stream clears the warning.
    assert tracker.note_frame(2.0, 1920, 1080) == []
    assert tracker.state(2.0) == "ok"


def test_a_moved_camera_is_flagged_once_and_needs_a_person_to_clear_it():
    tracker = make_tracker()
    tracker.note_frame(0.0, 1920, 1080)
    events = tracker.note_view(True, 0.8)
    assert len(events) == 1 and events[0].kind == "view_changed"
    assert tracker.state(1.0) == "degraded" and tracker.view_changed
    assert tracker.note_view(True, 0.9) == []
    confirmed = tracker.confirm_view()
    assert len(confirmed) == 1 and confirmed[0].kind == "view_confirmed"
    assert tracker.view_changed is False


def test_clock_drift_is_reported_once_per_episode_and_clears_when_it_is_fixed():
    tracker = make_tracker()
    tracker.note_frame(0.0, 1920, 1080)
    events = tracker.note_clock(185.0)
    assert len(events) == 1 and events[0].kind == "clock_drift"
    assert tracker.state(1.0) == "degraded"
    assert tracker.note_clock(200.0) == []
    assert tracker.note_clock(2.0) == []
    assert tracker.state(1.0) == "ok"
    assert len(tracker.note_clock(-120.0)) == 1


def test_an_operator_stopped_camera_is_off_not_broken():
    tracker = make_tracker()
    tracker.note_frame(0.0, 1920, 1080)
    tracker.mark_stopped()
    assert tracker.check(999.0) == []
    assert tracker.state(999.0) == "off"


# ---------------------------------------------------------------------------
# View guard
# ---------------------------------------------------------------------------


def scene(height=540, width=960):
    rng = np.random.default_rng(0)
    base = rng.normal(90, 25, (height // 2, width // 2, 3)).clip(0, 255)
    frame = cv2.GaussianBlur(cv2.resize(base.astype(np.uint8), (width, height)), (5, 5), 0)
    cv2.rectangle(frame, (100, 300), (300, 520), (200, 200, 200), -1)
    cv2.line(frame, (0, 250), (width, 260), (255, 255, 255), 3)
    return frame


def test_a_person_or_a_brighter_afternoon_is_not_a_moved_camera():
    frame = scene()
    reference = decode_reference(encode_reference(frame))
    assert change_fraction(reference, frame) == 0.0

    with_person = frame.copy()
    cv2.rectangle(with_person, (400, 260), (470, 520), (30, 30, 200), -1)
    assert (
        is_view_changed(reference, with_person, 0.4, ignore_boxes=[(400, 260, 470, 520)])[0]
        is False
    )

    brighter = np.clip(frame.astype(np.float32) * 1.35 + 25, 0, 255).astype(np.uint8)
    assert is_view_changed(reference, brighter, 0.4)[0] is False

    darker = (frame * 0.45).astype(np.uint8)
    assert is_view_changed(reference, darker, 0.4)[0] is False


def test_a_knocked_or_turned_camera_is_caught():
    frame = scene()
    reference = decode_reference(encode_reference(frame))

    matrix = cv2.getRotationMatrix2D((480, 270), 3.0, 1.0)
    matrix[0, 2] += 40
    matrix[1, 2] += 12
    knocked = cv2.warpAffine(frame, matrix, (960, 540))
    changed, fraction = is_view_changed(reference, knocked, 0.4)
    assert changed and fraction > 0.4

    wall = np.full((540, 960, 3), 120, np.uint8)
    assert is_view_changed(reference, wall, 0.4)[0] is True


# ---------------------------------------------------------------------------
# Clock probe
# ---------------------------------------------------------------------------


def test_the_device_clock_is_read_from_its_own_rtsp_answer():
    headers = (
        "RTSP/1.0 401 Unauthorized\r\n"
        "CSeq: 1\r\n"
        "Date: Wed, 17 Dec 2026 07:30:00 GMT\r\n"
        'WWW-Authenticate: Digest realm="IP Camera"\r\n'
    )
    parsed = parse_rtsp_date(headers)
    assert parsed == datetime(2026, 12, 17, 7, 30, tzinfo=UTC)
    assert drift_seconds(parsed, datetime(2026, 12, 17, 7, 34, tzinfo=UTC)) == -240
    assert parse_rtsp_date("RTSP/1.0 200 OK\r\nCSeq: 1\r\n") is None


# ---------------------------------------------------------------------------
# API: a DVR channel is configured by channel, not by typing a path
# ---------------------------------------------------------------------------


@pytest.fixture
def dvr_policy(monkeypatch):
    monkeypatch.setattr(settings, "ALLOWED_RTSP_PREFIXES", "rtsp://192.168.10.")
    monkeypatch.setattr(settings, "APP_ENV", "dev")


async def test_a_dvr_camera_stores_the_main_stream_path_the_fields_describe(
    test_client, dvr_policy
):
    response = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "قناة 2 — خط التعبئة",
            "source_type": "dvr",
            "source_uri": build_dvr_uri("hikvision", "192.168.10.40", None, 2, "main"),
            "dvr_vendor": "hikvision",
            "dvr_channel": 2,
            "dvr_stream": "main",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["dvr_vendor"] == "hikvision" and body["dvr_channel"] == 2
    assert body["dvr_stream"] == "main"
    assert body["source_uri"].startswith("rtsp://192.168.10.40")


async def test_a_substream_url_submitted_as_main_is_refused(test_client, dvr_policy):
    response = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "خطأ في البث",
            "source_type": "dvr",
            "source_uri": build_dvr_uri("hikvision", "192.168.10.40", None, 1, "sub"),
            "dvr_vendor": "hikvision",
            "dvr_channel": 1,
            "dvr_stream": "main",
        },
    )
    assert response.status_code == 400
    assert "/Streaming/Channels/101" in response.json()["detail"]


async def test_dvr_fields_are_rejected_on_a_plain_rtsp_camera(test_client, dvr_policy):
    response = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "RTSP عادي",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.20/live",
            "dvr_channel": 1,
        },
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# The Telegram wire format, against a local Bot API stand-in
# ---------------------------------------------------------------------------


class _BotApiStandIn:
    """A tiny HTTP server that records what the handler actually sends."""

    def __init__(self) -> None:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.requests: list[dict] = []
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - stdlib naming
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                stand_in.requests.append(
                    {
                        "path": self.path,
                        "content_type": self.headers.get("Content-Type", ""),
                        "body": body,
                    }
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                # WhatsApp uploads media first and refers to it by id afterwards.
                if self.path.endswith("/media"):
                    self.wfile.write(b'{"id": "media-abc"}')
                else:
                    self.wfile.write(b'{"ok": true, "result": {}}')

            def log_message(self, *args):  # keep the test output clean
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


async def test_the_alert_reaches_the_supervisor_with_the_frame_attached(monkeypatch, tmp_path):
    import app.alerts.telegram_handler as telegram

    stand_in = _BotApiStandIn()
    monkeypatch.setattr(telegram, "_TELEGRAM_API", stand_in.base_url)
    await telegram.aclose_shared_client()
    frame_dir = tmp_path / "camera_7"
    frame_dir.mkdir()
    (frame_dir / "violation_1.jpg").write_bytes(b"\xff\xd8\xff\xe0fakejpeg")

    handler = telegram.TelegramHandler(
        token="test-token", chat_ids=["4242"], frames_dir=str(tmp_path)
    )
    from app.core.violation_checker import ViolationEvent

    sent = await handler.send(
        ViolationEvent(
            camera_id=7,
            violation_type="NO-Safety Vest",
            confidence=0.91,
            frame_path="camera_7/violation_1.jpg",
            violation_id=12,
            zone="خط التعبئة",
            occurred_at=datetime(2026, 12, 17, 9, 5, tzinfo=UTC),
        )
    )
    await telegram.aclose_shared_client()
    stand_in.close()

    assert sent is True
    assert len(stand_in.requests) == 1
    request = stand_in.requests[0]
    # The photo goes out with the caption, so the supervisor sees the person.
    assert request["path"].endswith("/bottest-token/sendPhoto")
    assert request["content_type"].startswith("multipart/form-data")
    assert b"fakejpeg" in request["body"]
    text = request["body"].decode("utf-8", "ignore")
    assert "بدون سترة عاكسة" in text and "خط التعبئة" in text
    assert "4242" in text


async def test_without_a_frame_it_still_sends_the_arabic_message(monkeypatch):
    import app.alerts.telegram_handler as telegram

    stand_in = _BotApiStandIn()
    monkeypatch.setattr(telegram, "_TELEGRAM_API", stand_in.base_url)
    await telegram.aclose_shared_client()
    handler = telegram.TelegramHandler(token="test-token", chat_ids=["4242"])
    from app.core.violation_checker import ViolationEvent

    sent = await handler.send(
        ViolationEvent(camera_id=3, violation_type="NO-Hardhat", confidence=0.8)
    )
    await telegram.aclose_shared_client()
    stand_in.close()

    assert sent is True
    assert stand_in.requests[0]["path"].endswith("/bottest-token/sendMessage")
    assert "بدون خوذة سلامة".encode() in stand_in.requests[0]["body"]


# ---------------------------------------------------------------------------
# WhatsApp Cloud API, the same alert over a second channel
# ---------------------------------------------------------------------------


async def test_the_whatsapp_alert_uploads_the_frame_then_sends_it_with_the_caption(
    monkeypatch, tmp_path
):
    import json

    import app.alerts.whatsapp_handler as whatsapp

    stand_in = _BotApiStandIn()
    monkeypatch.setattr(whatsapp, "_GRAPH", stand_in.base_url)
    await whatsapp.aclose_shared_client()
    frame_dir = tmp_path / "camera_9"
    frame_dir.mkdir()
    (frame_dir / "violation_2.jpg").write_bytes(b"\xff\xd8\xff\xe0whatsappjpeg")

    handler = whatsapp.WhatsAppCloudHandler(
        token="cloud-token",
        phone_number_id="109999",
        recipients=["201234567890"],
        frames_dir=str(tmp_path),
        api_version="v21.0",
    )
    from app.core.violation_checker import ViolationEvent

    sent = await handler.send(
        ViolationEvent(
            camera_id=9,
            violation_type="NO-Gloves",
            confidence=0.88,
            frame_path="camera_9/violation_2.jpg",
            violation_id=21,
            zone="ورشة اللحام",
            occurred_at=datetime(2026, 12, 17, 9, 5, tzinfo=UTC),
        )
    )
    await whatsapp.aclose_shared_client()
    stand_in.close()

    assert sent is True
    assert [r["path"] for r in stand_in.requests] == [
        "/v21.0/109999/media",
        "/v21.0/109999/messages",
    ]
    upload, message = stand_in.requests
    # The image is a real upload, not a URL the phone has to reach.
    assert b"whatsappjpeg" in upload["body"]
    assert upload["content_type"].startswith("multipart/form-data")

    payload = json.loads(message["body"])
    assert payload["messaging_product"] == "whatsapp"
    assert payload["to"] == "201234567890"
    assert payload["type"] == "image"
    assert payload["image"]["id"] == "media-abc"
    # The same Arabic caption as Telegram, naming the zone and the Cairo time.
    caption = payload["image"]["caption"]
    assert "بدون قفازات" in caption and "ورشة اللحام" in caption and "11:05 ص" in caption


async def test_a_configured_template_is_used_for_a_message_outside_the_24_hour_window(
    monkeypatch, tmp_path
):
    import json

    import app.alerts.whatsapp_handler as whatsapp

    stand_in = _BotApiStandIn()
    monkeypatch.setattr(whatsapp, "_GRAPH", stand_in.base_url)
    await whatsapp.aclose_shared_client()
    handler = whatsapp.WhatsAppCloudHandler(
        token="cloud-token",
        phone_number_id="109999",
        recipients=["201234567890"],
        frames_dir=str(tmp_path),
        template_name="ppe_alert_ar",
        # No frame in this test, so the text template is the one that carries the alert:
        # an image-header template cannot be sent without an image.
        text_template_name="ppe_alert_ar",
        template_language="ar",
    )
    from app.core.violation_checker import ViolationEvent

    sent = await handler.send(
        ViolationEvent(camera_id=4, violation_type="NO-Hardhat", confidence=0.9)
    )
    await whatsapp.aclose_shared_client()
    stand_in.close()

    assert sent is True
    payload = json.loads(stand_in.requests[-1]["body"])
    assert payload["type"] == "template"
    assert payload["template"]["name"] == "ppe_alert_ar"
    assert payload["template"]["language"]["code"] == "ar"
    assert "بدون خوذة سلامة" in payload["template"]["components"][0]["parameters"][0]["text"]


# ---------------------------------------------------------------------------
# The vendor table is data, and the emulator behaves like the vendor
# ---------------------------------------------------------------------------


def test_a_new_vendor_family_is_one_table_entry(monkeypatch):
    """Adding a brand must not need code: the templates carry the differences."""
    from app.camera import dvr as dvr_module

    extra = dvr_module.DvrVendor(
        key="axis",
        label="Axis",
        note="test family",
        main_path="/axis-media/media.amp?videocodec=h264&resolution={ch_main}",
        sub_path="/axis-media/media.amp?videocodec=h264&resolution={ch_sub}",
        auth="digest",
        sends_date=True,
    )
    monkeypatch.setitem(dvr_module.VENDORS, "axis", extra)
    assert dvr_module.dvr_path("axis", 2, "main").endswith("resolution=201")
    assert dvr_module.build_dvr_uri("axis", "192.168.10.9", None, 2, "sub") == (
        "rtsp://192.168.10.9:554/axis-media/media.amp?videocodec=h264&resolution=202"
    )
    assert dvr_module.dvr_fields_match(
        "rtsp://192.168.10.9:554/axis-media/media.amp?videocodec=h264&resolution=202",
        "axis",
        2,
        "sub",
    )


async def _raw_rtsp(port: int, request: str) -> str:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request.encode())
    await writer.drain()
    data = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=3)
    writer.close()
    return data.decode("latin-1")


async def test_the_emulated_devices_challenge_the_way_their_family_does():
    from scripts.rtsp_device_emulator import PROFILES, start_device

    request = (
        "DESCRIBE rtsp://127.0.0.1:{port}/Streaming/Channels/101 RTSP/1.0\r\n"
        "CSeq: 1\r\nAccept: application/sdp\r\n\r\n"
    )
    for vendor in ("hikvision", "dahua", "uniview"):
        device = await start_device(vendor, upstream_port=1, username="admin", password="pw")
        reply = await _raw_rtsp(device.listen_port, request.format(port=device.listen_port))
        await device.stop()
        assert reply.startswith("RTSP/1.0 401"), (vendor, reply)
        if PROFILES[vendor].auth == "digest":
            assert "WWW-Authenticate: Digest" in reply, vendor
            assert 'qop="auth"' in reply and "nonce=" in reply
        else:
            assert "WWW-Authenticate: Basic" in reply, vendor
        # Which devices state their own clock is a vendor difference the product must
        # survive: without the header, drift is unknown, not zero.
        assert ("\r\nDate: " in reply) is PROFILES[vendor].sends_date, vendor


async def test_a_wrong_password_is_refused_by_the_emulated_device():
    import base64

    from scripts.rtsp_device_emulator import start_device

    device = await start_device("dahua", upstream_port=1, username="admin", password="right")
    wrong = base64.b64encode(b"admin:wrong").decode()
    request = (
        f"DESCRIBE rtsp://127.0.0.1:{device.listen_port}/cam/realmonitor RTSP/1.0\r\n"
        "CSeq: 1\r\n"
        f"Authorization: Basic {wrong}\r\n\r\n"
    )
    reply = await _raw_rtsp(device.listen_port, request)
    await device.stop()
    assert reply.startswith("RTSP/1.0 401")


def test_the_health_reasons_quote_the_numbers_the_camera_actually_measured():
    """The card must not say one resolution in its chip and another in its sentence.

    Every reason is built from the measured value, so a supervisor reading "640×360"
    above a sentence saying "640×640" cannot happen: both come from the same snapshot.
    """
    tracker = HealthTracker(
        1, stale_seconds=20, min_width=960, min_height=540, drift_warn_seconds=60
    )
    tracker.note_frame(0.0, 640, 360)
    tracker.note_clock(-192)
    tracker.note_view(True, 0.7)
    snapshot = tracker.snapshot(0.5)
    reasons = " ".join(snapshot["reasons"])

    assert snapshot["resolution"] == {"width": 640, "height": 360}
    assert "640×360" in reasons
    assert "640×640" not in reasons

    # The clock sentence carries the measured drift, formatted, not a template number.
    assert "3 دقائق و12 ثانية" in reasons
    assert snapshot["clock_drift_seconds"] == -192

    # A different stream produces different numbers, which is only possible if the
    # sentence reads the value instead of carrying one.
    other = HealthTracker(2, stale_seconds=20, min_width=960, min_height=540, drift_warn_seconds=60)
    other.note_frame(0.0, 704, 480)
    other_reasons = " ".join(other.snapshot(0.5)["reasons"])
    assert "704×480" in other_reasons and "640×360" not in other_reasons


def test_a_blind_camera_states_how_long_it_has_been_silent():
    tracker = HealthTracker(
        1, stale_seconds=20, min_width=960, min_height=540, drift_warn_seconds=60
    )
    tracker.note_frame(0.0, 1920, 1080)
    tracker.check(200.0)
    reasons = " ".join(tracker.snapshot(200.0)["reasons"])
    # 200 seconds is 3 دقائق و20 ثانية, from the measured age.
    assert "3 دقائق و20 ثانية" in reasons


# ---------------------------------------------------------------------------
# One staleness threshold: health and the running check read the same number
# ---------------------------------------------------------------------------


class _NoDetector:
    def detect(self, frame) -> list:
        return []


def _entry_with_cadence(interval: float):
    from app.camera.manager import CameraManager, _CameraEntry

    entry = _CameraEntry(camera_id=1, source=None)
    entry.frame_interval_seconds = interval
    entry.health = HealthTracker(
        1,
        stale_seconds=settings.CAMERA_FRAME_STALE_SECONDS,
        min_width=960,
        min_height=540,
        drift_warn_seconds=60,
    )
    CameraManager._sync_health_threshold(entry)
    return entry, CameraManager


def test_there_is_only_one_staleness_threshold():
    """Two thresholds with different scales were the whole defect; the second is gone."""
    assert not hasattr(settings, "CAMERA_HEALTH_STALE_SECONDS")


@pytest.mark.parametrize("interval", [0.0, 4.0, 20.0, 45.0])
def test_a_camera_never_reads_ok_past_its_own_running_threshold(interval):
    entry, manager = _entry_with_cadence(interval)
    threshold = manager._stale_after(entry)
    assert entry.health.stale_seconds == threshold
    entry.health.note_frame(1000.0, 1920, 1080)
    # The transition happens exactly where the running check gives up on the camera.
    assert entry.health.state(1000.0 + threshold - 0.1) == "ok"
    assert entry.health.state(1000.0 + threshold + 0.1) == "blind"


def test_a_slow_camera_is_not_called_blind_while_it_is_still_on_time():
    entry, manager = _entry_with_cadence(20.0)
    entry.health.note_frame(1000.0, 1920, 1080)
    # A frame every 20 seconds is on time. The old fixed 20-second health threshold called
    # that blind while the running check still called the camera running.
    assert manager._stale_after(entry) == 60.0
    assert entry.health.state(1025.0) == "ok"


def test_the_api_snapshot_judges_silence_with_the_running_threshold():
    import time as _time

    from app.camera.manager import CameraManager, _CameraEntry

    manager = CameraManager(_NoDetector())
    entry = _CameraEntry(camera_id=9, source=None)
    entry.frame_interval_seconds = 20.0
    entry.health = HealthTracker(
        9, stale_seconds=20, min_width=960, min_height=540, drift_warn_seconds=60
    )
    manager._entries[9] = entry

    entry.health.note_frame(_time.monotonic() - 25.0, 1920, 1080)
    assert manager.camera_health(9)["state"] == "ok"
    entry.health.note_frame(_time.monotonic() - 65.0, 1920, 1080)
    assert manager.camera_health(9)["state"] == "blind"


# ---------------------------------------------------------------------------
# An unread clock is not a clock that agrees
# ---------------------------------------------------------------------------


def test_an_unmeasured_clock_says_so_instead_of_rendering_nothing():
    tracker = HealthTracker(
        1, stale_seconds=20, min_width=960, min_height=540, drift_warn_seconds=60
    )
    tracker.note_frame(0.0, 1920, 1080)

    # Never asked: the card has to say that, because nothing at all reads as "no drift".
    snapshot = tracker.snapshot(0.5)
    assert snapshot["clock_drift_seconds"] is None
    assert snapshot["clock_measured"] is False
    assert "لم تُقرأ ساعة الـDVR بعد" in snapshot["clock_note"]

    # Asked, and the device stated nothing: a different fact, so a different sentence.
    tracker.note_clock(None)
    snapshot = tracker.snapshot(0.5)
    assert snapshot["clock_measured"] is False
    assert "لا يذكر ساعته" in snapshot["clock_note"]

    # Measured and within tolerance: the note disappears, and the clock is a fact.
    tracker.note_clock(4.0)
    snapshot = tracker.snapshot(0.5)
    assert snapshot["clock_measured"] is True
    assert snapshot["clock_note"] is None
    assert snapshot["clock_drift_seconds"] == 4.0


def test_a_disabled_clock_probe_says_so_rather_than_looking_clean():
    tracker = HealthTracker(
        1,
        stale_seconds=20,
        min_width=960,
        min_height=540,
        drift_warn_seconds=60,
        clock_probe_enabled=False,
    )
    tracker.note_frame(0.0, 1920, 1080)
    assert "معطّل" in tracker.snapshot(0.5)["clock_note"]
