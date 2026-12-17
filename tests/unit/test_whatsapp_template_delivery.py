"""The WhatsApp template path: the payload Meta documents, and what a refusal records.

Every assertion about the request body below matches a documented example, not a memory
of the API (the module docstring of `app/alerts/whatsapp_handler.py` lists the pages and
the date they were read). The stand-in server answers the two endpoints the handler uses,
so each test runs the real code path over a real socket instead of asserting on a mock.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.core.violation_checker import ViolationEvent

JPEG = b"\xff\xd8\xff\xe0whatsappjpeg"


class _CloudApiStandIn:
    """A Graph API stand-in: records requests, answers from a scripted queue."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.media_reply: tuple[int, object] = (200, {"id": "media-abc"})
        self.message_replies: list[tuple[int, object]] = []
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - the http.server spelling
                length = int(self.headers.get("Content-Length") or 0)
                stand_in.requests.append(
                    {
                        "path": self.path,
                        "body": self.rfile.read(length),
                        "content_type": self.headers.get("Content-Type", ""),
                        "authorization": self.headers.get("Authorization", ""),
                    }
                )
                if self.path.endswith("/media"):
                    status, payload = stand_in.media_reply
                elif stand_in.message_replies:
                    status, payload = stand_in.message_replies.pop(0)
                else:
                    status, payload = 200, {"messages": [{"id": "wamid.one"}]}
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args) -> None:  # keep the test output clean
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

    def messages(self) -> list[dict]:
        """The parsed bodies of every request sent to /messages, in order."""
        return [
            json.loads(request["body"])
            for request in self.requests
            if request["path"].endswith("/messages")
        ]


@pytest.fixture
async def cloud_api(monkeypatch):
    import app.alerts.whatsapp_handler as whatsapp

    await whatsapp.aclose_shared_client()
    stand_in = _CloudApiStandIn()
    monkeypatch.setattr(whatsapp, "_GRAPH", stand_in.base_url)
    try:
        yield stand_in
    finally:
        await whatsapp.aclose_shared_client()
        stand_in.close()


@pytest.fixture
def make_handler():
    import app.alerts.whatsapp_handler as whatsapp

    def build(**options):
        settings = {
            "token": "cloud-token",
            "phone_number_id": "109999",
            "recipients": ["201234567890"],
            "frames_dir": "/nonexistent",
            "api_version": "v21.0",
            "template_name": whatsapp.PHOTO_TEMPLATE_NAME,
            "template_language": "ar",
        }
        settings.update(options)
        return whatsapp.WhatsAppCloudHandler(**settings)

    return build


@pytest.fixture
def frame(tmp_path: Path) -> Path:
    folder = tmp_path / "camera_77"
    folder.mkdir()
    path = folder / "violation_3.jpg"
    path.write_bytes(JPEG)
    return path


def _violation(**overrides) -> ViolationEvent:
    fields = {
        "camera_id": 77,
        "violation_type": "NO-Gloves",
        "confidence": 0.88,
        "violation_id": 21,
        "zone": "ورشة اللحام",
        "occurred_at": datetime(2026, 12, 17, 9, 5, tzinfo=UTC),
    }
    fields.update(overrides)
    return ViolationEvent(**fields)


# ---------------------------------------------------------------------------
# The shape Meta documents
# ---------------------------------------------------------------------------


async def test_a_violation_outside_the_window_is_the_documented_template_message(
    cloud_api, make_handler, frame
):
    """Photo header + body parameters, exactly as the utility-template page shows it."""
    handler = make_handler(frames_dir=str(frame.parents[1]))

    sent = await handler.send(_violation(frame_path="camera_77/violation_3.jpg"))

    assert sent is True
    assert [request["path"] for request in cloud_api.requests] == [
        "/v21.0/109999/media",
        "/v21.0/109999/messages",
    ]
    assert cloud_api.messages() == [
        {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": "201234567890",
            "type": "template",
            "template": {
                "name": "nexora_alert_photo",
                "language": {"code": "ar"},
                "components": [
                    {
                        "type": "header",
                        "parameters": [{"type": "image", "image": {"id": "media-abc"}}],
                    },
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": "مخالفة سلامة: بدون قفازات"},
                            {"type": "text", "text": "كاميرا 77"},
                            {"type": "text", "text": "ورشة اللحام"},
                            {"type": "text", "text": "—"},
                            {"type": "text", "text": "17 ديسمبر 2026 — 11:05 ص"},
                            {"type": "text", "text": "21"},
                        ],
                    },
                ],
            },
        }
    ]
    # The evidence frame is a real upload, not a URL the phone has to reach.
    assert b"whatsappjpeg" in cloud_api.requests[0]["body"]
    assert cloud_api.requests[0]["content_type"].startswith("multipart/form-data")
    assert handler.last_error is None


async def test_without_a_photo_the_same_alert_goes_as_the_text_template(cloud_api, make_handler):
    """An image-header template cannot be sent without an image, so a second template."""
    handler = make_handler()

    sent = await handler.send(_violation())

    assert sent is True
    payload = cloud_api.messages()[0]
    assert payload["template"]["name"] == "nexora_alert"
    assert [component["type"] for component in payload["template"]["components"]] == ["body"]


async def test_named_parameters_carry_the_documented_parameter_name(cloud_api, make_handler):
    """A template created with {{camera}} and friends needs `parameter_name`, not order."""
    handler = make_handler(template_parameter_format="named")

    await handler.send(_violation())

    body = cloud_api.messages()[0]["template"]["components"][0]
    assert body == {
        "type": "body",
        "parameters": [
            {
                "type": "text",
                "parameter_name": "alert_summary",
                "text": "مخالفة سلامة: بدون قفازات",
            },
            {"type": "text", "parameter_name": "camera", "text": "كاميرا 77"},
            {"type": "text", "parameter_name": "zone", "text": "ورشة اللحام"},
            {"type": "text", "parameter_name": "site", "text": "—"},
            {"type": "text", "parameter_name": "time", "text": "17 ديسمبر 2026 — 11:05 ص"},
            {"type": "text", "parameter_name": "alert_id", "text": "21"},
        ],
    }


async def test_a_parameter_is_one_line_never_empty_and_capped(cloud_api, make_handler):
    import app.alerts.whatsapp_handler as whatsapp

    assert whatsapp.parameter_value("ورشة\nاللحام\tالثانية") == "ورشة اللحام الثانية"
    assert whatsapp.parameter_value(None) == "—"
    assert whatsapp.parameter_value("   ") == "—"
    assert len(whatsapp.parameter_value("س" * 5000)) == 1024

    handler = make_handler()
    await handler.send(_violation(zone="ورشة\nاللحام", violation_id=None))

    values = [
        item["text"] for item in cloud_api.messages()[0]["template"]["components"][0]["parameters"]
    ]
    assert values[2] == "ورشة اللحام"
    assert values[5] == "—"


def test_the_submission_document_carries_the_body_the_code_fills():
    """The client submits this text; the code fills these parameters. They are one thing."""
    import app.alerts.whatsapp_handler as whatsapp

    document = Path(__file__).resolve().parents[2] / "docs" / "WHATSAPP_TEMPLATES_AR.md"
    text = document.read_text(encoding="utf-8")

    assert whatsapp.TEMPLATE_BODY_AR in text, "the document no longer quotes the code's body"
    assert whatsapp.TEMPLATE_BODY_AR.count("{{") == len(whatsapp.ALERT_PARAMETERS)
    for index, name in enumerate(whatsapp.ALERT_PARAMETERS, start=1):
        assert f"{{{{{index}}}}}" in whatsapp.TEMPLATE_BODY_AR
        assert name in text, f"the document never explains parameter {name}"
    positions = [text.index(name) for name in whatsapp.ALERT_PARAMETERS]
    assert positions == sorted(positions), "the document lists the parameters out of order"


async def test_a_health_alert_carries_the_health_summary(cloud_api, make_handler):
    handler = make_handler()

    sent = await handler.send_health(camera_id=77, kind="stream_lost", detail="منذ 3 دقائق")

    assert sent is True
    parameters = cloud_api.messages()[0]["template"]["components"][0]["parameters"]
    assert parameters[0]["text"] == "الكاميرا لا تبث فيديو: منذ 3 دقائق"
    assert parameters[1]["text"] == "كاميرا 77"
    assert parameters[3]["text"] == "—"  # no site known
    assert parameters[5]["text"] == "—"  # a health notice has no violation id


# ---------------------------------------------------------------------------
# A refusal is recorded, classified, and never silent
# ---------------------------------------------------------------------------


def _graph_error(code: int, details: str = "", status: int = 400) -> tuple[int, dict]:
    return status, {
        "error": {
            "message": f"(#{code}) something",
            "type": "OAuthException",
            "code": code,
            "error_data": {"messaging_product": "whatsapp", "details": details},
            "fbtrace_id": "Az8trace",
        }
    }


async def test_a_rejected_template_is_classified_and_left_on_last_error(
    cloud_api, make_handler, caplog
):
    """132001 is what every send looks like while the template is unapproved or rejected."""
    caplog.set_level(logging.ERROR)
    cloud_api.message_replies = [
        _graph_error(132001, "Template name does not exist in the translation")
    ]
    handler = make_handler()

    sent = await handler.send(_violation())

    assert sent is False
    failure = handler.last_failure
    assert failure is not None
    assert failure.category == "template"
    assert failure.retryable is False
    assert failure.code == 132001
    assert failure.template == "nexora_alert"
    assert handler.last_error_code == "no_template_for_language"
    assert "nexora_alert" in handler.last_error_detail
    assert "132001" in handler.last_error_detail
    # The log carries Meta's identifiers and never the token or the request body.
    assert "code=no_template_for_language" in caplog.text
    assert "meta_code=132001" in caplog.text and "category=template" in caplog.text
    assert "fbtrace=Az8trace" in caplog.text
    assert "cloud-token" not in caplog.text


async def test_a_paused_template_is_not_retried(cloud_api, make_handler):
    cloud_api.message_replies = [_graph_error(132015)]
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert handler.last_failure.category == "template"
    assert handler.last_failure.retryable is False
    assert handler.last_error_code == "template_paused"
    assert "low quality" in handler.last_error_detail


async def test_a_rate_limit_is_retried_once_then_reported(cloud_api, make_handler, monkeypatch):
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_RETRY_DELAY_SECONDS", 0.0)
    cloud_api.message_replies = [_graph_error(130429), _graph_error(130429)]
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert handler.last_failure.category == "transient"
    assert handler.last_failure.retryable is True
    assert handler.last_error_code == "rate_limited"
    assert len(cloud_api.messages()) == 2  # the first refusal, then one more attempt


async def test_a_closed_window_without_a_template_names_the_missing_template(
    cloud_api, make_handler
):
    """131047 is the failure of a channel with no approved template, and it says so."""
    cloud_api.message_replies = [
        _graph_error(131047, "More than 24 hours have passed since the recipient last replied")
    ]
    handler = make_handler(template_name="")  # nothing approved: free-form only

    assert await handler.send(_violation()) is False
    assert handler.last_failure.category == "config"
    assert handler.last_error_code == "outside_service_window"
    assert "template" in handler.last_error_detail
    # The free-form path is what ran, so no template was sent.
    assert cloud_api.messages()[0]["type"] == "text"


async def test_a_non_json_error_page_is_transient_instead_of_crashing(
    cloud_api, make_handler, monkeypatch
):
    """A gateway page is a 5xx: Meta never processed it, so it is worth one more try."""
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_RETRY_DELAY_SECONDS", 0.0)
    page = (502, b"<html><body>Bad gateway</body></html>")
    cloud_api.message_replies = [page, page]
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert handler.last_failure.category == "transient"
    assert handler.last_failure.code is None
    assert len(cloud_api.messages()) == 2


async def test_a_failed_photo_upload_still_delivers_the_alert_and_says_why(
    cloud_api, make_handler, frame, caplog
):
    caplog.set_level(logging.WARNING)
    cloud_api.media_reply = _graph_error(131053, "Media upload failed")
    handler = make_handler(frames_dir=str(frame.parents[1]))

    sent = await handler.send(_violation(frame_path="camera_77/violation_3.jpg"))

    assert sent is True
    assert cloud_api.messages()[0]["template"]["name"] == "nexora_alert"
    assert "meta_code=131053" in caplog.text
    # The alert itself went out, so nothing is left claiming it failed.
    assert handler.last_error is None


async def test_a_refused_recipient_does_not_stop_the_next_one(cloud_api, make_handler):
    cloud_api.message_replies = [_graph_error(131026), (200, {"messages": [{"id": "wamid.two"}]})]
    handler = make_handler(recipients=["201234567890", "201000000000"])

    sent = await handler.send(_violation())

    assert sent is False  # one recipient did not get it
    assert [body["to"] for body in cloud_api.messages()] == ["201234567890", "201000000000"]
    assert handler.last_failure.category == "recipient"


async def test_an_unreachable_api_is_transient_and_does_not_raise(
    cloud_api, make_handler, monkeypatch
):
    import app.alerts.whatsapp_handler as whatsapp

    # Port 9 (discard) refuses the connection, which is the network failing, not Meta.
    monkeypatch.setattr(whatsapp, "_GRAPH", "http://127.0.0.1:9")
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert handler.last_failure.category == "transient"
    assert handler.last_failure.retryable is True


async def test_an_unconfigured_channel_records_why_it_sent_nothing(cloud_api, make_handler, caplog):
    caplog.set_level(logging.ERROR)
    handler = make_handler(token="")

    assert await handler.send(_violation()) is False
    assert handler.last_failure.category == "config"
    assert handler.last_error_code == "not_configured"
    assert cloud_api.requests == []


async def test_a_successful_send_clears_a_previous_failure(cloud_api, make_handler):
    cloud_api.message_replies = [_graph_error(130429), _graph_error(130429)]
    handler = make_handler()
    await handler.send(_violation())
    assert handler.last_error is not None

    assert await handler.send(_violation()) is True
    assert handler.last_error is None and handler.last_failure is None


# ---------------------------------------------------------------------------
# The two settings a client may need, before they are declared in config.py
# ---------------------------------------------------------------------------


async def test_the_text_template_name_can_come_from_the_environment(
    cloud_api, make_handler, monkeypatch
):
    """A client whose text template is named differently sets one variable, not code."""
    monkeypatch.setenv("WHATSAPP_TEXT_TEMPLATE_NAME", "factory_alert_text")
    handler = make_handler()

    await handler.send(_violation())

    assert cloud_api.messages()[0]["template"]["name"] == "factory_alert_text"


async def test_the_parameter_format_can_come_from_the_environment(
    cloud_api, make_handler, monkeypatch
):
    """A template created with named variables needs the format declared, not guessed."""
    monkeypatch.setenv("WHATSAPP_TEMPLATE_PARAMETER_FORMAT", "named")
    handler = make_handler()

    await handler.send(_violation())

    first = cloud_api.messages()[0]["template"]["components"][0]["parameters"][0]
    assert first["parameter_name"] == "alert_summary"


async def test_an_unknown_parameter_format_falls_back_to_positional_and_says_so(
    cloud_api, make_handler, monkeypatch, caplog
):
    caplog.set_level(logging.WARNING)
    monkeypatch.setenv("WHATSAPP_TEMPLATE_PARAMETER_FORMAT", "positional-ish")
    handler = make_handler()

    await handler.send(_violation())

    first = cloud_api.messages()[0]["template"]["components"][0]["parameters"][0]
    assert "parameter_name" not in first
    assert "WHATSAPP_TEMPLATE_PARAMETER_FORMAT" in caplog.text


# ---------------------------------------------------------------------------
# Delivery details the first pass left unasserted
# ---------------------------------------------------------------------------


async def test_a_refused_request_is_tried_once_more_and_can_succeed(
    cloud_api, make_handler, monkeypatch
):
    """Meta answered, so nothing reached the supervisor: one more attempt is safe."""
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_RETRY_DELAY_SECONDS", 0.0)
    cloud_api.message_replies = [_graph_error(131016), (200, {"messages": [{"id": "wamid.2"}]})]
    handler = make_handler()

    assert await handler.send(_violation()) is True
    assert len(cloud_api.messages()) == 2
    assert handler.last_error is None and handler.last_failure is None


async def test_a_non_retryable_refusal_is_not_tried_again(cloud_api, make_handler, monkeypatch):
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_RETRY_DELAY_SECONDS", 0.0)
    cloud_api.message_replies = [_graph_error(132001), (200, {"messages": [{"id": "wamid.3"}]})]
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert len(cloud_api.messages()) == 1


async def test_a_network_error_is_recorded_and_not_retried(cloud_api, make_handler, monkeypatch):
    """The request may have arrived and only the reply been lost: no second copy."""
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_GRAPH", "http://127.0.0.1:9")
    handler = make_handler()

    assert await handler.send(_violation()) is False
    failure = handler.last_failure
    assert failure.category == "transient"
    assert failure.retryable is True  # worth another try later, by a human or a scheduler
    assert handler.last_error_code == "network_error"
    assert whatsapp.should_retry(failure) is False  # but not by this handler, right now


def test_should_retry_only_a_refusal_that_came_back_as_a_response():
    import app.alerts.whatsapp_handler as whatsapp

    refused = whatsapp.classify_error(400, {"error": {"code": 130429}})
    rejected = whatsapp.classify_error(400, {"error": {"code": 132001}})
    unreachable = whatsapp.DeliveryFailure(
        code_name="network_error",
        category="transient",
        retryable=True,
        reason_en="the request to Meta could not be completed",
        detail="ConnectError",
    )

    assert whatsapp.should_retry(refused) is True
    assert whatsapp.should_retry(rejected) is False
    assert whatsapp.should_retry(unreachable) is False


async def test_the_upload_declares_the_content_type_of_the_frame(cloud_api, make_handler, tmp_path):
    """A PNG frame sent as image/jpeg is a rejected upload and a lost photo."""
    folder = tmp_path / "camera_88"
    folder.mkdir()
    (folder / "violation_4.png").write_bytes(b"\x89PNG\r\n\x1a\nframe")
    handler = make_handler(frames_dir=str(tmp_path))

    assert await handler.send(_violation(camera_id=88, frame_path="camera_88/violation_4.png"))

    upload = cloud_api.requests[0]
    assert b"image/png" in upload["body"]
    assert b'name="messaging_product"' in upload["body"]
    assert upload["authorization"] == "Bearer cloud-token"


async def test_an_oversized_frame_is_not_uploaded_and_the_alert_still_goes(
    cloud_api, make_handler, tmp_path, caplog
):
    caplog.set_level(logging.WARNING)
    folder = tmp_path / "camera_99"
    folder.mkdir()
    (folder / "violation_5.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"x" * (5 * 1024 * 1024))
    handler = make_handler(frames_dir=str(tmp_path))

    assert await handler.send(_violation(camera_id=99, frame_path="camera_99/violation_5.jpg"))

    assert [request["path"] for request in cloud_api.requests] == ["/v21.0/109999/messages"]
    assert cloud_api.messages()[0]["template"]["name"] == "nexora_alert"
    assert "too large" in caplog.text


async def test_one_upload_serves_every_recipient(cloud_api, make_handler, frame):
    handler = make_handler(
        frames_dir=str(frame.parents[1]), recipients=["201234567890", "201000000000"]
    )

    assert await handler.send(_violation(frame_path="camera_77/violation_3.jpg"))

    paths = [request["path"] for request in cloud_api.requests]
    assert paths.count("/v21.0/109999/media") == 1
    assert paths.count("/v21.0/109999/messages") == 2
    assert {body["template"]["name"] for body in cloud_api.messages()} == {"nexora_alert_photo"}


async def test_an_absolute_frame_path_is_used_as_given(cloud_api, make_handler, frame):
    """The caller already resolved the path; looking it up under frames_dir loses the photo."""
    handler = make_handler(frames_dir="/nonexistent")

    assert await handler.send(_violation(frame_path=str(frame)))

    assert cloud_api.requests[0]["path"] == "/v21.0/109999/media"
    assert cloud_api.messages()[0]["template"]["name"] == "nexora_alert_photo"


async def test_a_recipient_is_normalized_before_it_is_sent(cloud_api, make_handler):
    import app.alerts.whatsapp_handler as whatsapp

    assert whatsapp.configured_recipients("+20 100-000-0000, 201234567890") == [
        "+201000000000",
        "201234567890",
    ]
    assert whatsapp.configured_recipients(" , ") == []
    handler = make_handler(recipients=["+20 100 000 0000"])

    await handler.send(_violation())

    assert cloud_api.messages()[0]["to"] == "+201000000000"


async def test_a_failure_belongs_to_the_alert_that_failed(make_handler):
    """One handler instance, two cameras alerting at once: neither may see the other's reason.

    The dispatcher reads `last_error` after `send` returns, in the same task it awaited
    it in, so the reason has to be per task and not per object.
    """
    import asyncio

    import app.alerts.whatsapp_handler as whatsapp

    handler = make_handler()

    async def failing_alert():
        handler._fail(whatsapp.classify_error(400, {"error": {"code": 132001}}))
        await asyncio.sleep(0.01)
        return handler.last_error

    async def clean_alert():
        await asyncio.sleep(0.002)
        handler._reset()  # what every send does before it starts
        await asyncio.sleep(0.02)
        return handler.last_error

    failed_reason, other_reason = await asyncio.gather(failing_alert(), clean_alert())

    assert failed_reason is not None and "132001" in failed_reason
    assert other_reason is None


async def test_a_frame_that_is_no_longer_on_disk_still_delivers_the_alert(
    cloud_api, make_handler, tmp_path, caplog
):
    """The frame is deleted between capture and send: the photo is lost, the alert is not."""
    caplog.set_level(logging.WARNING)
    handler = make_handler(frames_dir=str(tmp_path))

    assert await handler.send(_violation(frame_path="camera_5/gone.jpg"))

    assert [request["path"] for request in cloud_api.requests] == ["/v21.0/109999/messages"]
    assert cloud_api.messages()[0]["template"]["name"] == "nexora_alert"
    assert "missing" in caplog.text


async def test_a_health_notice_without_detail_reads_as_one_sentence(cloud_api, make_handler):
    handler = make_handler()

    assert await handler.send_health(camera_id=77, kind="stream_restored", detail=None)

    parameters = cloud_api.messages()[0]["template"]["components"][0]["parameters"]
    assert parameters[0]["text"] == "عاد بث الكاميرا"


# ---------------------------------------------------------------------------
# The pair the alert log and the screen read
# ---------------------------------------------------------------------------

# The alert path's codes, plus the four this channel proposed to it. A WhatsApp refusal
# that is none of these would reach the screen as an untranslated code.
AGREED_CODES = {
    "no_template_for_language",
    "chat_not_found",
    "outside_service_window",
    "auth_failed",
    "rate_limited",
    "media_too_large",
    "network_error",
    "not_configured",
    "handler_raised",
    "handler_failed",
    "template_mismatch",
    "template_paused",
    "recipient_unreachable",
    "account_restricted",
}


def test_every_refusal_feeds_a_code_the_screen_can_translate():
    import app.alerts.whatsapp_handler as whatsapp

    produced = {entry[0] for entry in whatsapp._ERROR_CODES.values()}
    produced |= {
        whatsapp._UNKNOWN_CODE[0],
        whatsapp._SERVER_ERROR[0],
        whatsapp._UNREACHABLE[0],
    }
    assert produced <= AGREED_CODES, f"codes with no translation: {produced - AGREED_CODES}"


async def test_the_refusal_feeds_the_code_column_and_the_english_detail(cloud_api, make_handler):
    """`error_msg` takes the code and `error_detail` the sentence: one author each."""
    cloud_api.message_replies = [_graph_error(132001, "Template name does not exist")]
    handler = make_handler()

    await handler.send(_violation())

    assert handler.last_error_code == "no_template_for_language"
    detail = handler.last_error_detail
    assert detail.startswith("WhatsApp refused the message:")
    assert "nexora_alert" in detail and "WhatsApp code 132001" in detail
    assert "trace Az8trace" in detail
    # `last_error` is the detail, not the code, so a caller cannot put a sentence into the
    # column the screen translates.
    assert handler.last_error == detail


async def test_a_successful_send_feeds_neither_column(cloud_api, make_handler):
    handler = make_handler()

    assert await handler.send(_violation()) is True
    assert handler.last_error_code is None and handler.last_error_detail is None


# ---------------------------------------------------------------------------
# Aggressive: both sides of every limit
# ---------------------------------------------------------------------------


async def test_a_parameter_at_the_limit_is_kept_whole_and_one_over_is_cut(cloud_api, make_handler):
    import app.alerts.whatsapp_handler as whatsapp

    assert len(whatsapp.parameter_value("س" * 1023)) == 1023
    assert len(whatsapp.parameter_value("س" * 1024)) == 1024
    assert len(whatsapp.parameter_value("س" * 1025)) == 1024
    handler = make_handler()

    await handler.send(_violation(zone="س" * 1025))

    parameters = cloud_api.messages()[0]["template"]["components"][0]["parameters"]
    assert len(parameters[2]["text"]) == 1024


async def test_a_frame_of_exactly_the_limit_is_uploaded_and_one_byte_more_is_not(
    cloud_api, make_handler, tmp_path
):
    limit = 5 * 1024 * 1024
    for name, size in (("exact", limit), ("over", limit + 1)):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "frame.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"x" * (size - 4))
    exact = make_handler(frames_dir=str(tmp_path / "exact"))
    over = make_handler(frames_dir=str(tmp_path / "over"))

    assert await exact.send(_violation(frame_path="frame.jpg"))
    assert await over.send(_violation(frame_path="frame.jpg"))

    paths = [request["path"] for request in cloud_api.requests]
    assert paths == [
        "/v21.0/109999/media",
        "/v21.0/109999/messages",
        "/v21.0/109999/messages",
    ]
    assert [body["template"]["name"] for body in cloud_api.messages()] == [
        "nexora_alert_photo",
        "nexora_alert",
    ]


async def test_the_free_form_caption_and_body_are_cut_at_their_limits(
    cloud_api, make_handler, frame
):
    handler = make_handler(template_name="", frames_dir=str(frame.parents[1]))

    await handler.send(_violation(frame_path="camera_77/violation_3.jpg", zone="س" * 1100))
    await handler.send(_violation(zone="س" * 5000))

    caption, text = cloud_api.messages()
    assert caption["type"] == "image" and len(caption["image"]["caption"]) == 1024
    assert text["type"] == "text" and len(text["text"]["body"]) == 4096


async def test_the_same_number_written_twice_is_one_alert(cloud_api, make_handler):
    """A comma in the setting must not deliver the same alert twice."""
    handler = make_handler(recipients=["201000000000", "+20 100 000 0000"])

    assert await handler.send(_violation())

    assert [body["to"] for body in cloud_api.messages()] == ["201000000000"]


async def test_a_recipient_that_is_not_a_number_is_dropped(cloud_api, make_handler):
    handler = make_handler(recipients=["not-a-number", "   "])

    assert await handler.send(_violation()) is False
    assert handler.last_error_code == "not_configured"
    assert cloud_api.requests == []


async def test_extra_values_do_not_change_the_parameter_count():
    """The count is the template's, not the caller's: an extra key must not shift it."""
    import app.alerts.whatsapp_handler as whatsapp

    template = whatsapp.AlertTemplate(name="nexora_alert", language="ar")
    values = dict.fromkeys(whatsapp.ALERT_PARAMETERS, "x")
    values["unexpected"] = "y"

    message = template.message(values)

    assert len(message["template"]["components"][0]["parameters"]) == len(whatsapp.ALERT_PARAMETERS)


async def test_a_template_with_no_language_is_refused_before_any_request(cloud_api, make_handler):
    handler = make_handler(template_language="")

    assert await handler.send(_violation()) is False
    assert handler.last_error_code == "not_configured"
    assert "language" in handler.last_error_detail
    assert cloud_api.requests == []


# ---------------------------------------------------------------------------
# Aggressive: malformed and truncated input
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        [],
        "boom",
        42,
        {"error": "boom"},
        {"error": {"code": "132001"}},
        {"error": {"error_data": None}},
        {"error": {"error_data": "x"}},
        {"error": {"code": 132001, "error_data": {"details": "x" * 10000}}},
        {},
    ],
)
def test_a_malformed_error_object_is_classified_without_crashing(payload):
    import app.alerts.whatsapp_handler as whatsapp

    failure = whatsapp.classify_error(400, payload, template="nexora_alert")

    assert failure.code_name in AGREED_CODES
    assert len(failure.log_message()) < 700
    if payload == {"error": {"code": 132001, "error_data": {"details": "x" * 10000}}}:
        assert failure.code_name == "no_template_for_language"
        assert len(failure.alert_log_detail()) < 1000  # alert_log.error_msg is 1000 wide
    else:
        assert failure.code_name == "handler_failed"


async def test_a_truncated_json_reply_is_classified_and_recorded(
    cloud_api, make_handler, monkeypatch
):
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_RETRY_DELAY_SECONDS", 0.0)
    broken = (400, b'{"error": {"code": 132')
    cloud_api.message_replies = [broken, broken]
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert handler.last_error_code == "handler_failed"
    assert handler.last_failure.code is None
    # A body we cannot read is an unknown refusal, and an unknown refusal gets one more
    # attempt like any other: nothing arrived, so a second copy is impossible.
    assert len(cloud_api.messages()) == 2


async def test_a_500_is_retried_and_a_200_with_no_message_id_is_still_accepted(
    cloud_api, make_handler, monkeypatch
):
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_RETRY_DELAY_SECONDS", 0.0)
    cloud_api.message_replies = [(500, b"oops"), (200, {"messages": []})]
    handler = make_handler()

    assert await handler.send(_violation()) is True
    assert len(cloud_api.messages()) == 2
    assert handler.last_error_code is None


# ---------------------------------------------------------------------------
# Aggressive: the retry, and a session that expires between two alerts
# ---------------------------------------------------------------------------


async def test_a_retry_does_not_upload_the_photo_again(cloud_api, make_handler, frame, monkeypatch):
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_RETRY_DELAY_SECONDS", 0.0)
    cloud_api.message_replies = [_graph_error(131016), (200, {"messages": [{"id": "wamid.9"}]})]
    handler = make_handler(frames_dir=str(frame.parents[1]))

    assert await handler.send(_violation(frame_path="camera_77/violation_3.jpg"))

    paths = [request["path"] for request in cloud_api.requests]
    assert paths == ["/v21.0/109999/media", "/v21.0/109999/messages", "/v21.0/109999/messages"]


async def test_a_retry_that_fails_differently_reports_the_second_refusal(
    cloud_api, make_handler, monkeypatch
):
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_RETRY_DELAY_SECONDS", 0.0)
    cloud_api.message_replies = [_graph_error(130429), _graph_error(132001)]
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert handler.last_error_code == "no_template_for_language"
    assert handler.last_failure.retryable is False
    assert len(cloud_api.messages()) == 2  # never a third


async def test_a_token_that_expires_between_two_alerts_stops_the_second(
    cloud_api, make_handler, monkeypatch
):
    """The nearest thing this channel has to a session dying mid-flow."""
    import app.alerts.whatsapp_handler as whatsapp

    monkeypatch.setattr(whatsapp, "_RETRY_DELAY_SECONDS", 0.0)
    cloud_api.message_replies = [(200, {"messages": [{"id": "wamid.1"}]}), _graph_error(190)]
    handler = make_handler()

    assert await handler.send(_violation()) is True
    assert await handler.send(_violation()) is False
    assert handler.last_error_code == "auth_failed"
    assert len(cloud_api.messages()) == 2  # an expired token is not retried


# ---------------------------------------------------------------------------
# Aggressive: the same operation fired twice at once
# ---------------------------------------------------------------------------


async def test_two_alerts_at_the_same_moment_each_keep_their_own_outcome(cloud_api, make_handler):
    """One refusal and one success, concurrently: neither task may see the other's reason."""
    import asyncio

    cloud_api.message_replies = [_graph_error(132001), (200, {"messages": [{"id": "wamid.2"}]})]
    handler = make_handler()

    async def send_once():
        sent = await handler.send(_violation())
        return sent, handler.last_error_code

    outcomes = sorted(await asyncio.gather(send_once(), send_once()), key=str)

    assert outcomes == [(False, "no_template_for_language"), (True, None)]
    assert len(cloud_api.messages()) == 2  # one message per send, no fan-out


async def test_two_alerts_at_once_do_not_duplicate_a_recipient(cloud_api, make_handler):
    import asyncio

    handler = make_handler(recipients=["201000000000", "201000000000"])

    await asyncio.gather(handler.send(_violation()), handler.send(_violation()))

    assert [body["to"] for body in cloud_api.messages()] == ["201000000000", "201000000000"]
