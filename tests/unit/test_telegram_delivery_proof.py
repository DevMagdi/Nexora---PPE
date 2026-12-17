"""The delivery proof script, exercised against a stand-in for the Bot API.

The real proof is a run against api.telegram.org (scripts/prove_telegram_delivery.py).
What this test protects is the script itself: that it sends the labelled Arabic alert
with the evidence frame, keeps Telegram's message id as the record, exercises the
failure path and reads the failed attempt back out of alert_log, and never lets the bot
token reach the evidence file.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

GOOD_CHAT = "4242"
BAD_CHAT = "1000000000000"
TOKEN = "123456:probe-secret-token"


class _BotApiStandIn:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.next_message_id = 500
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self, status: int, payload: dict) -> None:
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):  # noqa: N802 - stdlib naming
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                method = self.path.rsplit("/", 1)[-1]
                stand_in.requests.append({"method": method, "body": raw})
                if method == "getMe":
                    self._answer(
                        200,
                        {
                            "ok": True,
                            "result": {
                                "id": 777,
                                "is_bot": True,
                                "first_name": "Nexora",
                                "username": "nexora_alerts_bot",
                            },
                        },
                    )
                    return
                if method == "getUpdates":
                    self._answer(
                        200,
                        {
                            "ok": True,
                            "result": [
                                {
                                    "update_id": 1,
                                    "message": {
                                        "message_id": 9,
                                        "date": 1766000000,
                                        "text": "/start",
                                        "from": {"first_name": "Site Supervisor"},
                                        "chat": {"id": 4242, "type": "private"},
                                    },
                                }
                            ],
                        },
                    )
                    return
                payload = json.loads(raw) if raw[:1] == b"{" else {}
                chat_id = str(payload.get("chat_id", ""))
                if method == "getChat":
                    if chat_id == BAD_CHAT:
                        self._answer(
                            400,
                            {
                                "ok": False,
                                "error_code": 400,
                                "description": "Bad Request: chat not found",
                            },
                        )
                    else:
                        self._answer(
                            200,
                            {
                                "ok": True,
                                "result": {
                                    "id": int(chat_id),
                                    "type": "private",
                                    "first_name": "Site Supervisor",
                                },
                            },
                        )
                    return
                if chat_id == BAD_CHAT or f'name="chat_id"\r\n\r\n{BAD_CHAT}'.encode() in raw:
                    self._answer(
                        400,
                        {
                            "ok": False,
                            "error_code": 400,
                            "description": "Bad Request: chat not found",
                        },
                    )
                    return
                stand_in.next_message_id += 1
                message = {
                    "message_id": stand_in.next_message_id,
                    "chat": {"id": int(chat_id or GOOD_CHAT), "type": "private"},
                    "date": 1766000000,
                }
                if method == "sendPhoto":
                    message["photo"] = [{"file_size": 2048}]
                    message["caption"] = "caption"
                else:
                    message["text"] = "text"
                self._answer(200, {"ok": True, "result": message})

            def log_message(self, *args):  # keep test output clean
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


async def test_the_probe_keeps_telegrams_record_and_the_failed_attempt(tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "TELEGRAM_TIMEOUT_SECONDS", 5.0)
    stand_in = _BotApiStandIn()
    frame_dir = tmp_path / "frames" / "camera_1"
    frame_dir.mkdir(parents=True)
    frame = frame_dir / "violation_1.jpg"
    frame.write_bytes(b"\xff\xd8\xff\xe0probe-jpeg")

    from scripts.prove_telegram_delivery import run_probe

    evidence = await run_probe(
        token=TOKEN,
        chat_ids=[GOOD_CHAT],
        frames_dir=str(tmp_path / "frames"),
        frame=str(frame),
        evidence_dir=str(tmp_path / "evidence"),
        api_base=stand_in.base_url,
        bad_chat_id=BAD_CHAT,
        db_url=f"sqlite+aiosqlite:///{tmp_path}/probe.db",
    )
    stand_in.close()

    # A real message left through the provider's photo path and Telegram answered with
    # the message it created: that is the delivery record.
    assert evidence["verdict"] == "delivered-and-recorded"
    assert evidence["bot"]["username"] == "nexora_alerts_bot"
    assert evidence["chats"][0]["chat"]["type"] == "private"
    assert evidence["delivery"]["delivered"] is True
    assert evidence["delivery"]["message_id"] == 501
    sent = [r for r in evidence["delivery"]["attempts"] if r["method"] == "sendPhoto"]
    assert sent and sent[0]["http_status"] == 200 and sent[0]["message"]["photo_sizes"] == 1

    # The supervisor must be able to tell a proof run from a real violation.
    assert "اختبار قناة التنبيه" in evidence["delivery"]["text"]
    assert "القناة تعمل" in evidence["delivery"]["text"]
    assert "ليست مخالفة حقيقية" in evidence["delivery"]["text"]
    assert "بدون خوذة سلامة" in evidence["delivery"]["text"]
    body = next(r["body"] for r in stand_in.requests if r["method"] == "sendPhoto")
    assert b"probe-jpeg" in body

    # The failure path: Telegram refuses, the handler reports failure, and the
    # dispatcher's own record says so.
    failure = evidence["failure"]
    assert failure["handler_returned_failure"] is True
    assert failure["error_code"] == 400
    assert failure["description"] == "Bad Request: chat not found"
    assert failure["alert_log"]["handler_type"] == "telegram"
    assert failure["alert_log"]["success"] is False
    assert failure["alert_log"]["error_msg"]

    # The token is a secret: it is not in the evidence file, and the file is on disk.
    written = Path(evidence["evidence_file"]).read_text(encoding="utf-8")
    assert TOKEN not in written
    assert "delivered-and-recorded" in written


async def test_without_a_token_nothing_is_sent(tmp_path):
    from scripts.prove_telegram_delivery import run_probe

    evidence = await run_probe(
        token="",
        chat_ids=[GOOD_CHAT],
        frames_dir=str(tmp_path),
        frame=None,
        evidence_dir=str(tmp_path / "evidence"),
        db_url=f"sqlite+aiosqlite:///{tmp_path}/probe.db",
    )
    assert evidence["verdict"].startswith("no-token")
    assert evidence["delivery"]["attempts"] == []


async def test_a_reply_to_the_message_is_recorded_as_device_side_proof(tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "TELEGRAM_TIMEOUT_SECONDS", 5.0)
    from scripts import prove_telegram_delivery as probe

    replies = [
        {
            "update_id": 9,
            "message": {
                "message_id": 77,
                "date": 1766000100,
                "text": "وصل",
                "from": {"first_name": "Site Supervisor"},
                "reply_to_message": {"message_id": 501},
            },
        }
    ]
    calls = {"n": 0}

    async def fake_bot_api(client, base, token, method, **kwargs):
        if method != "getUpdates":
            return {"http_status": 200, "ok": True, "result": {}}
        calls["n"] += 1
        return {"http_status": 200, "ok": True, "result": replies if calls["n"] > 1 else []}

    monkeypatch.setattr(probe, "_bot_api", fake_bot_api)
    monkeypatch.setattr(probe.asyncio, "sleep", _no_sleep)

    proof = await probe._await_reply(None, "http://unused", TOKEN, 501, seconds=30)

    assert proof["proved"] is True
    assert proof["reply_message_id"] == 77
    assert proof["text"] == "وصل"


async def _no_sleep(_seconds):
    return None


def test_the_evidence_time_is_iso():
    from scripts.prove_telegram_delivery import _iso

    rendered = _iso(int(datetime(2026, 12, 17, 9, 5, tzinfo=UTC).timestamp()))
    assert rendered.startswith("2026-12-17")


async def test_a_chat_id_can_be_discovered_from_the_bots_own_updates(tmp_path, monkeypatch):
    """The installer presses Start; the bot knows the chat id, nobody has to type it."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "TELEGRAM_TIMEOUT_SECONDS", 5.0)
    stand_in = _BotApiStandIn()
    from scripts.prove_telegram_delivery import run_probe

    evidence = await run_probe(
        token=TOKEN,
        chat_ids=[],
        frames_dir=str(tmp_path),
        frame=None,
        evidence_dir=str(tmp_path / "evidence"),
        api_base=stand_in.base_url,
        discover_chat=True,
        check_failure=False,
        db_url=None,
    )
    stand_in.close()

    assert evidence["discovered_chat"] == str(GOOD_CHAT)
    assert evidence["chats"][0]["chat_id"] == str(GOOD_CHAT)
    assert evidence["delivery"]["delivered"] is True
    assert evidence["delivery"]["message_id"] is not None
