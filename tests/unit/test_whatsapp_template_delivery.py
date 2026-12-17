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
    assert "القالب nexora_alert" in handler.last_error
    assert "132001" in handler.last_error
    # The log carries Meta's identifiers and never the token or the request body.
    assert "code=132001" in caplog.text and "category=template" in caplog.text
    assert "fbtrace=Az8trace" in caplog.text
    assert "cloud-token" not in caplog.text


async def test_a_paused_template_is_not_retried(cloud_api, make_handler):
    cloud_api.message_replies = [_graph_error(132015)]
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert handler.last_failure.category == "template"
    assert handler.last_failure.retryable is False
    assert "جودة" in handler.last_error


async def test_a_rate_limit_is_marked_retryable(cloud_api, make_handler):
    cloud_api.message_replies = [_graph_error(130429)]
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert handler.last_failure.category == "transient"
    assert handler.last_failure.retryable is True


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
    assert "قالب" in handler.last_error
    # The free-form path is what ran, so no template was sent.
    assert cloud_api.messages()[0]["type"] == "text"


async def test_a_non_json_error_page_is_transient_instead_of_crashing(cloud_api, make_handler):
    cloud_api.message_replies = [(502, b"<html><body>Bad gateway</body></html>")]
    handler = make_handler()

    assert await handler.send(_violation()) is False
    assert handler.last_failure.category == "transient"
    assert handler.last_failure.code is None


async def test_a_failed_photo_upload_still_delivers_the_alert_and_says_why(
    cloud_api, make_handler, frame, caplog
):
    caplog.set_level(logging.WARNING)
    cloud_api.media_reply = _graph_error(131053, "Media upload failed")
    handler = make_handler(frames_dir=str(frame.parents[1]))

    sent = await handler.send(_violation(frame_path="camera_77/violation_3.jpg"))

    assert sent is True
    assert cloud_api.messages()[0]["template"]["name"] == "nexora_alert"
    assert "code=131053" in caplog.text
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
    assert "غير مهيأ" in handler.last_error
    assert cloud_api.requests == []


async def test_a_successful_send_clears_a_previous_failure(cloud_api, make_handler):
    cloud_api.message_replies = [_graph_error(130429)]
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
