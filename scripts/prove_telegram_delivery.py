#!/usr/bin/env python3
"""Prove that a Nexora alert reaches a supervisor's phone, through the real Bot API.

Why this script exists
----------------------
The unit tests send alerts to a local stand-in for api.telegram.org. A stand-in proves
the request shape, not delivery: it cannot tell you whether the token is live, whether
the chat exists, whether the bot is allowed to post there, or whether Telegram accepted
the photo. This probe goes to the real Bot API and keeps Telegram's own answers as
evidence:

* ``getMe``   - which bot the token belongs to (so the evidence names the sender).
* ``getChat`` - that the chat id is a real chat, and what kind of chat it is.
* the ``sendPhoto``/``sendMessage`` response - Telegram's record of the message it
  created: its ``message_id``, the chat it landed in, its date, and (for a photo) the
  stored photo sizes. That is the provider's delivery record, not our log line.
* optionally, ``getUpdates`` - if the supervisor replies to the message, the reply
  quotes ``reply_to_message.message_id``, which is device-side proof that a phone
  received it.

It then exercises the failure path, because a channel that only reports success is not
monitored at all: the same handler is pointed at a chat that cannot receive, Telegram's
error is recorded, and the real ``AlertDispatcher`` writes the failed attempt to
``alert_log``. That row is read back so the evidence shows what the operator would see.

The message the supervisor receives is labelled as a test. A real-looking violation
alert must never arrive at a plant as a proof run.

Usage
-----
    TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... \\
        python scripts/prove_telegram_delivery.py --frame /path/to/evidence.jpg

    # what it wrote
    jq . evidence/telegram-delivery-proof.json

Options: ``--chat-id`` (repeatable, defaults to ``TELEGRAM_CHAT_ID``), ``--frame``,
``--evidence-dir``, ``--await-reply SECONDS``, ``--bad-chat-id``, ``--skip-failure``,
``--api-base`` (only for the probe's own test; the default is the real API).

The bot token is read from the environment or ``.env`` and is never printed, never
written to the evidence file, and never included in an error message.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

if __package__ in (None, ""):  # run as `python scripts/prove_telegram_delivery.py`
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.alerts.arabic import render_violation_message
from app.alerts.dispatcher import AlertDispatcher
from app.core.config import settings
from app.core.violation_checker import ViolationEvent

TEST_BANNER = (
    "🔧 اختبار قناة التنبيه — القناة تعمل ✅\nهذه ليست مخالفة حقيقية، ولا حاجة لاتخاذ أي إجراء."
)
DEFAULT_BAD_CHAT_ID = "1000000000000"


def _iso(epoch: int | float | None) -> str | None:
    if not epoch:
        return None
    return datetime.fromtimestamp(epoch, UTC).astimezone().isoformat()


def _short_chat(chat: dict | None) -> dict | None:
    if not chat:
        return None
    keep = {k: chat.get(k) for k in ("id", "type", "title", "username", "first_name")}
    return {k: v for k, v in keep.items() if v is not None}


async def _bot_api(client: httpx.AsyncClient, base: str, token: str, method: str, **kwargs) -> dict:
    """One Bot API call, returning Telegram's answer. Never raises, never echoes the URL."""
    url = f"{base}/bot{token}/{method}"
    try:
        response = await client.post(url, **kwargs)
    except Exception as exc:  # network failure: report the type, not the URL
        return {"transport_error": type(exc).__name__}
    try:
        body = response.json()
    except Exception:
        body = None
    answer = {
        "http_status": response.status_code,
        "ok": bool(body.get("ok")) if isinstance(body, dict) else None,
    }
    if isinstance(body, dict):
        if body.get("result") is not None:
            answer["result"] = body["result"]
        if body.get("description"):
            answer["description"] = body["description"]
        if body.get("error_code") is not None:
            answer["error_code"] = body["error_code"]
    return answer


async def _discover_chat_id(client: httpx.AsyncClient, base: str, token: str) -> str | None:
    """The newest chat that has messaged the bot.

    Telegram will not accept a bot username where a chat id belongs, and an installer
    should not have to hunt for a number: once the supervisor presses Start, the bot's
    own updates carry the chat. This is the same value the Bot API would deliver to.
    """
    answer = await _bot_api(client, base, token, "getUpdates", json={"timeout": 0, "limit": 100})
    found: list[str] = []
    for update in answer.get("result") or []:
        message = update.get("message") or update.get("my_chat_member") or {}
        chat = message.get("chat") or {}
        if chat.get("id") is not None and chat.get("type") in {"private", "group", "supergroup"}:
            found.append(str(chat["id"]))
    return found[-1] if found else None


def _record_from_message(message: dict | None) -> dict | None:
    """The parts of Telegram's Message object that prove this specific message exists."""
    if not message:
        return None
    record = {
        "message_id": message.get("message_id"),
        "chat": _short_chat(message.get("chat")),
        "date": message.get("date"),
        "date_iso": _iso(message.get("date")),
    }
    if message.get("photo"):
        record["photo_sizes"] = len(message["photo"])
        record["photo_bytes"] = message["photo"][-1].get("file_size")
    if message.get("caption"):
        record["caption"] = message["caption"]
    if message.get("text"):
        record["text"] = message["text"]
    return record


def _recording_client(records: list[dict], timeout: float) -> httpx.AsyncClient:
    """The handler's own client, plus a hook that keeps each provider response.

    The hook reads the response body before the handler sees it, so the record is
    Telegram's answer and not our interpretation of it.
    """

    async def hook(response: httpx.Response) -> None:
        method = response.request.url.path.rsplit("/", 1)[-1]
        try:
            await response.aread()
            body = response.json()
        except Exception:
            body = None
        record = {
            "method": method,
            "http_status": response.status_code,
            "ok": bool(body.get("ok")) if isinstance(body, dict) else None,
            "message": _record_from_message(body.get("result")) if isinstance(body, dict) else None,
        }
        if isinstance(body, dict) and body.get("description"):
            record["description"] = body["description"]
        if isinstance(body, dict) and body.get("error_code") is not None:
            record["error_code"] = body["error_code"]
        records.append(record)

    return httpx.AsyncClient(
        timeout=timeout,
        limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
        event_hooks={"response": [hook]},
    )


async def _ensure_alert_log_db(db_url: str):
    """A private database for the failure record, so a proof run cannot touch a live one."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    import app.db.session as db_session
    from app.db.models import Base

    engine = create_async_engine(db_url, future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    previous = db_session.AsyncSessionLocal
    # record_alert_log() imports this name at call time, so this is the same code path
    # the camera manager's dispatcher uses, writing to the probe's database.
    db_session.AsyncSessionLocal = factory
    return engine, factory, previous


async def run_probe(
    *,
    token: str,
    chat_ids: list[str],
    frames_dir: str,
    frame: str | None,
    evidence_dir: str,
    api_base: str = "https://api.telegram.org",
    bad_chat_id: str = DEFAULT_BAD_CHAT_ID,
    await_reply_seconds: int = 0,
    discover_chat: bool = False,
    check_failure: bool = True,
    db_url: str | None = None,
) -> dict:
    """Send one real alert, keep Telegram's answers, exercise the failure path."""
    import app.alerts.telegram_handler as telegram

    evidence: dict = {
        "generated_at": datetime.now(UTC).isoformat(),
        "api_base": api_base,
        "bot": None,
        "chats": [],
        "delivery": {"attempts": [], "delivered": False},
        "failure": None,
        "reply_proof": None,
        "verdict": "not-run",
    }

    if not token:
        evidence["verdict"] = "no-token: set TELEGRAM_BOT_TOKEN, nothing was sent"
        return _write_evidence(evidence, evidence_dir, token)
    if not chat_ids and not discover_chat:
        evidence["verdict"] = "no-chat: set TELEGRAM_CHAT_ID, nothing was sent"
        return _write_evidence(evidence, evidence_dir, token)

    records: list[dict] = []
    client = _recording_client(records, settings.TELEGRAM_TIMEOUT_SECONDS)
    plain = httpx.AsyncClient(timeout=settings.TELEGRAM_TIMEOUT_SECONDS)

    previous_base = telegram._TELEGRAM_API
    previous_client = telegram._shared_client
    telegram._TELEGRAM_API = api_base
    telegram._shared_client = client

    try:
        me = await _bot_api(plain, api_base, token, "getMe")
        result = me.get("result") or {}
        evidence["bot"] = {
            "id": result.get("id"),
            "username": result.get("username"),
            "first_name": result.get("first_name"),
            "http_status": me.get("http_status"),
            "ok": me.get("ok"),
            "error": me.get("description") or me.get("transport_error"),
        }
        if not me.get("ok"):
            evidence["verdict"] = "token rejected by Telegram; nothing was sent"
            return _write_evidence(evidence, evidence_dir, token)

        if discover_chat:
            found = await _discover_chat_id(plain, api_base, token)
            evidence["discovered_chat"] = found
            if not found:
                evidence["verdict"] = (
                    "no-chat: the bot has never been messaged, so there is no chat to "
                    "deliver to; press Start in Telegram first"
                )
                return _write_evidence(evidence, evidence_dir, token)
            chat_ids = [found]

        for chat_id in chat_ids:
            chat = await _bot_api(plain, api_base, token, "getChat", json={"chat_id": chat_id})
            evidence["chats"].append(
                {
                    "chat_id": chat_id,
                    "ok": chat.get("ok"),
                    "http_status": chat.get("http_status"),
                    "chat": _short_chat(chat.get("result")),
                    "error": chat.get("description") or chat.get("transport_error"),
                }
            )

        violation = ViolationEvent(
            camera_id=1,
            violation_type="NO-Hardhat",
            confidence=0.93,
            frame_path=frame,
            violation_id=None,
            zone="خط التعبئة",
            occurred_at=datetime.now(UTC),
        )
        alert_text = render_violation_message(
            violation_type=violation.violation_type,
            camera_name="كاميرا 1 (اختبار)",
            site_name="مصنع اختبار",
            zone=violation.zone,
            occurred_at=violation.occurred_at,
            confidence=violation.confidence,
        )
        text = f"{TEST_BANNER}\n\n{alert_text}"
        evidence["delivery"]["text"] = text

        handler = telegram.TelegramHandler(token=token, chat_ids=chat_ids, frames_dir=frames_dir)
        delivered = await handler._deliver(text, frame)
        evidence["delivery"]["delivered"] = delivered
        evidence["delivery"]["attempts"] = records

        sent_message_id = None
        for record in records:
            if record.get("message"):
                sent_message_id = record["message"].get("message_id")
                break
        evidence["delivery"]["message_id"] = sent_message_id

        if await_reply_seconds and sent_message_id:
            evidence["reply_proof"] = await _await_reply(
                plain, api_base, token, sent_message_id, await_reply_seconds
            )

        if check_failure:
            evidence["failure"] = await _prove_failure(
                telegram=telegram,
                token=token,
                bad_chat_id=bad_chat_id,
                violation=violation,
                frames_dir=frames_dir,
                db_url=db_url,
                api_base=api_base,
            )

        delivered_ok = bool(evidence["delivery"]["delivered"]) and sent_message_id is not None
        failure_ok = not check_failure or (
            evidence["failure"].get("handler_returned_failure")
            and (evidence["failure"].get("alert_log") or {}).get("success") is False
        )
        evidence["verdict"] = (
            "delivered-and-recorded"
            if delivered_ok and failure_ok
            else "not-proven: see delivery/failure above"
        )
    finally:
        telegram._TELEGRAM_API = previous_base
        telegram._shared_client = previous_client
        await client.aclose()
        await plain.aclose()

    return _write_evidence(evidence, evidence_dir, token)


def _write_evidence(evidence: dict, evidence_dir: str, token: str) -> dict:
    """Always leave a file behind, even for a run that never sent anything."""
    Path(evidence_dir).mkdir(parents=True, exist_ok=True)
    out = Path(evidence_dir) / "telegram-delivery-proof.json"
    rendered = json.dumps(evidence, ensure_ascii=False, indent=2, default=str)
    if token:
        rendered = rendered.replace(token, "***")
    out.write_text(rendered, encoding="utf-8")
    evidence["evidence_file"] = str(out)
    return evidence


async def _await_reply(
    client: httpx.AsyncClient, base: str, token: str, message_id: int, seconds: int
) -> dict:
    """Device-side proof: the supervisor replied to the message, quoting its id."""
    deadline = asyncio.get_event_loop().time() + seconds
    offset = None
    seen: list[str] = []
    while asyncio.get_event_loop().time() < deadline:
        params = {"timeout": 5}
        if offset is not None:
            params["offset"] = offset
        answer = await _bot_api(client, base, token, "getUpdates", json=params)
        for update in answer.get("result") or []:
            offset = update.get("update_id", 0) + 1
            message = update.get("message") or {}
            quoted = (message.get("reply_to_message") or {}).get("message_id")
            seen.append(f"{message.get('message_id')}->{quoted}")
            if quoted == message_id:
                return {
                    "proved": True,
                    "reply_message_id": message.get("message_id"),
                    "from": (message.get("from") or {}).get("first_name"),
                    "date_iso": _iso(message.get("date")),
                    "text": message.get("text"),
                }
        await asyncio.sleep(2)
    return {"proved": False, "updates_seen": seen, "waited_seconds": seconds}


async def _prove_failure(
    *,
    telegram,
    token: str,
    bad_chat_id: str,
    violation: ViolationEvent,
    frames_dir: str,
    db_url: str | None,
    api_base: str,
) -> dict:
    """Point the same handler at a chat that cannot receive, and read the record back."""
    from app.db.repository import record_alert_log  # noqa: F401  (same import the dispatcher uses)

    engine = factory = previous_factory = None
    if db_url:
        engine, factory, previous_factory = await _ensure_alert_log_db(db_url)

    records: list[dict] = []
    client = _recording_client(records, settings.TELEGRAM_TIMEOUT_SECONDS)
    previous_client = telegram._shared_client
    telegram._shared_client = client
    outcome: dict = {"chat_id": bad_chat_id, "attempts": []}
    try:
        handler = telegram.TelegramHandler(
            token=token, chat_ids=[bad_chat_id], frames_dir=frames_dir
        )
        dispatcher = AlertDispatcher([handler])
        await dispatcher.dispatch(violation)
        outcome["attempts"] = records
        first = records[0] if records else {}
        outcome["http_status"] = first.get("http_status")
        outcome["error_code"] = first.get("error_code")
        outcome["description"] = first.get("description")
        outcome["handler_returned_failure"] = not any(r.get("ok") for r in records)

        if factory is not None:
            from sqlalchemy import select

            from app.db.models import AlertLog

            async with factory() as session:
                row = (
                    await session.execute(select(AlertLog).order_by(AlertLog.id.desc()).limit(1))
                ).scalar_one_or_none()
                if row is not None:
                    outcome["alert_log"] = {
                        "id": row.id,
                        "handler_type": row.handler_type,
                        "success": row.success,
                        "error_msg": row.error_msg,
                        "sent_at": row.sent_at.isoformat() if row.sent_at else None,
                    }
    finally:
        telegram._shared_client = previous_client
        await client.aclose()
        if engine is not None:
            await engine.dispose()
        if previous_factory is not None:
            import app.db.session as db_session

            db_session.AsyncSessionLocal = previous_factory
    return outcome


def _summary(evidence: dict) -> str:
    bot = evidence.get("bot") or {}
    lines = [
        f"bot: @{bot.get('username')} (id {bot.get('id')})"
        + (f" - {bot['error']}" if bot.get("error") else ""),
    ]
    if evidence.get("discovered_chat"):
        lines.append(f"discovered chat: {evidence['discovered_chat']}")
    for chat in evidence.get("chats") or []:
        target = chat.get("chat") or {}
        lines.append(
            f"chat {chat['chat_id']}: ok={chat['ok']} type={target.get('type')} "
            f"title={target.get('title') or target.get('first_name') or '-'}"
        )
    delivery = evidence.get("delivery") or {}
    lines.append(
        f"delivery: delivered={delivery.get('delivered')} message_id={delivery.get('message_id')}"
    )
    for attempt in delivery.get("attempts") or []:
        message = attempt.get("message") or {}
        lines.append(
            f"  {attempt['method']}: HTTP {attempt['http_status']} ok={attempt['ok']} "
            f"message_id={message.get('message_id')} date={message.get('date_iso')}"
        )
    failure = evidence.get("failure")
    if failure:
        lines.append(
            f"failure path: HTTP {failure.get('http_status')} "
            f"{failure.get('error_code')} {failure.get('description')}"
        )
        log = failure.get("alert_log")
        if log:
            lines.append(
                f"  alert_log #{log['id']}: handler={log['handler_type']} "
                f"success={log['success']} error={log['error_msg']}"
            )
    reply = evidence.get("reply_proof")
    if reply:
        lines.append(
            f"reply proof: proved={reply.get('proved')} reply_to={reply.get('reply_message_id')}"
        )
    lines.append(f"verdict: {evidence.get('verdict')}")
    lines.append(f"evidence: {evidence.get('evidence_file')}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--chat-id", action="append", default=None, help="repeatable")
    parser.add_argument("--frame", default=None, help="JPEG evidence frame to attach")
    parser.add_argument("--evidence-dir", default="evidence")
    parser.add_argument("--await-reply", type=int, default=0, metavar="SECONDS")
    parser.add_argument(
        "--discover-chat",
        action="store_true",
        help="use the newest chat that has messaged the bot instead of TELEGRAM_CHAT_ID",
    )
    parser.add_argument("--bad-chat-id", default=DEFAULT_BAD_CHAT_ID)
    parser.add_argument("--skip-failure", action="store_true")
    parser.add_argument("--api-base", default="https://api.telegram.org")
    args = parser.parse_args(argv)

    chat_ids = args.chat_id or [
        item.strip() for item in (settings.TELEGRAM_CHAT_ID or "").split(",") if item.strip()
    ]
    if args.discover_chat:
        chat_ids = []
    token = settings.TELEGRAM_BOT_TOKEN
    db_url = f"sqlite+aiosqlite:///{Path(args.evidence_dir).absolute()}/alert-log-probe.db"
    Path(args.evidence_dir).mkdir(parents=True, exist_ok=True)

    evidence = asyncio.run(
        run_probe(
            token=token,
            chat_ids=chat_ids,
            frames_dir=settings.FRAMES_DIR,
            frame=args.frame,
            evidence_dir=args.evidence_dir,
            api_base=args.api_base,
            bad_chat_id=args.bad_chat_id,
            await_reply_seconds=args.await_reply,
            discover_chat=args.discover_chat,
            check_failure=not args.skip_failure,
            db_url=db_url,
        )
    )
    print(_summary(evidence))
    return 0 if evidence.get("verdict") == "delivered-and-recorded" else 1


if __name__ == "__main__":
    sys.exit(main())
