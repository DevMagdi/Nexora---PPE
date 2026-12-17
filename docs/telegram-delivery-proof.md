# Proving a supervisor alert reaches a real phone

`scripts/prove_telegram_delivery.py` answers one question with evidence: does a Nexora
alert actually reach a supervisor's phone, through Telegram, on a device?

The unit tests point the Telegram handler at a local stand-in for `api.telegram.org`.
That proves the request shape. It cannot tell you whether the token is live, whether the
chat exists, whether the bot is allowed to post there, or whether Telegram accepted the
photo. This script talks to the real Bot API and keeps Telegram's own answers.

## What the script does

1. `getMe` — which bot the token belongs to, so the evidence names the sender.
2. `getChat` — the chat id is a real chat, and what kind (private, group, channel).
3. Sends the alert through the app's own handler (`TelegramHandler._deliver`, the same
   method `send()` calls) with the evidence frame attached as a photo, and records
   Telegram's response: HTTP status, `ok`, `message_id`, the chat it landed in, the
   message date, and the stored photo sizes. That response is the provider's record of
   the message it created, not our log line.
4. Optionally (`--await-reply SECONDS`) waits for the supervisor to reply. A reply
   quotes `reply_to_message.message_id`, which is device-side proof that a phone
   received the message.
5. Exercises the failure path: the same handler is pointed at a chat that cannot
   receive, Telegram's error is recorded, and the real `AlertDispatcher` writes the
   failed attempt to `alert_log` — the row is read back and included in the evidence.

The message is prefixed with `🔧 اختبار قناة التنبيه — ليست مخالفة حقيقية`. A
real-looking violation alert must never arrive at a plant as a proof run.

## What you need

- A bot token from [@BotFather](https://t.me/BotFather) (`/newbot`).
- The supervisor's chat id, or a group the bot has been added to.
- The bot must be able to reach the chat: press **Start** in a private chat, or add the
  bot to the group. Until then Telegram refuses with `400 chat not found` — which is
  the failure path, not a bug.
- `TELEGRAM_BOT_TOKEN` in the environment or `.env`, and either `TELEGRAM_CHAT_ID`
  (one id, or several comma separated) or `--discover-chat`, which takes the newest
  chat that has messaged the bot. An installer should not have to hunt for a chat id:
  Telegram rejects the bot's own username with `400 chat not found`, so after Start is
  pressed, `--discover-chat` is the reliable way to find it.

## Run it

```bash
TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... \
  python scripts/prove_telegram_delivery.py \
    --frame /path/to/evidence.jpg \
    --await-reply 180 \
    --evidence-dir evidence
```

It prints a summary and writes `evidence/telegram-delivery-proof.json`. Exit code 0
means delivered and the failure path recorded; anything else prints what is missing.

`--frame` is optional: without it the alert goes as text only, which proves the channel
but not that the evidence frame travels with it. For a proof run, attach a JPEG (or a
PNG — Telegram sniffs the content) that stands in for the violation frame, and say in
the report that it was a stand-in image.

## The proof run (17 December 2026)

Real bot, real chat, real device, Telegram's own answers.

| | |
| --- | --- |
| Bot | `@Nextorappe_bot`, id `9263897263`, name `NexOra PPE Alerts` (`getMe`) |
| Chat | private, id `1436213801`, `first_name` Memo, `@Memo9879` (`getChat`) |
| Send | `sendPhoto`, HTTP 200, `ok: true` |
| Telegram's record | `message_id 3`, chat `1436213801`, date `2026-12-17T13:00:06+02:00`, 4 photo sizes, 46,605 bytes, caption 231 characters |
| Recipient | Mo pasted the message he received on his phone; it matches the text below |
| Failure case | chat id `1000000000000` → HTTP 400 `Bad Request: chat not found`; `alert_log #2` `success=false` |

The message that arrived:

```
🔧 اختبار قناة التنبيه — القناة تعمل ✅
هذه ليست مخالفة حقيقية، ولا حاجة لاتخاذ أي إجراء.

⚠️ مخالفة سلامة: بدون خوذة سلامة
المصنع: مصنع اختبار
الكاميرا: كاميرا 1 (اختبار)
المنطقة: خط التعبئة
الوقت: 17 ديسمبر 2026 — 1:00 م
الثقة: 93%
```

The first attempt failed the same way for a different reason: the chat id given to the
bot was its own username (`Nexorappe_bot`), and Telegram answered `400 chat not found`.
A bot username is not a chat id, which is why `--discover-chat` exists.

**What this does and does not say.** It says: this bot, with this token, delivered this
alert with its evidence frame to this chat, and Telegram recorded the message; and when
the chat cannot receive, the handler reports failure and the failure is written down.
It does not say alerts are working end to end in production: production has no chat id
configured until someone sets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` for the
deployment, and no real violation frame has travelled this path yet — the frame in this
run was a synthetic test image.

## What the evidence means

| Field | Meaning |
| --- | --- |
| `bot.username` | which bot sent it |
| `chats[].chat.type` | private chat, group, channel |
| `delivery.message_id` | Telegram created a message with this id in that chat |
| `delivery.attempts[].message.date_iso` | Telegram's own timestamp for the message |
| `reply_proof.proved` | the supervisor replied to that exact message: a phone received it |
| `failure.alert_log` | the failed attempt as the product recorded it |

A `message_id` means Telegram accepted and stored the message for that chat. Telegram's
Bot API has no per-device delivery receipt, so the last step — a person looking at the
phone — is a screenshot from the supervisor, or `--await-reply` with a real reply. Both
belong in the report; neither is a log line.

## When delivery fails

- **The supervisor sees nothing.** That is what a failed alert looks like from the
  plant: silence.
- **The system records it** in `alert_log` (`handler_type='telegram'`,
  `success=false`, `error_msg='Handler reported failure (see handler logs for details)'`)
  and logs `Telegram <method> rejected (HTTP <status>)`. The token and the response body
  are deliberately kept out of both.
- **The error is Telegram's own**: `400 chat not found` (wrong id, or the bot was never
  started), `403 bot was blocked by the user` (the supervisor blocked it), `401
  Unauthorized` (token revoked or mistyped), `429 Too Many Requests` (rate limit).
- **Nothing on the dashboard shows a failed alert.** `alert_log` is written but not
  surfaced in the UI or the API today, so a dead channel is silent to everyone except
  someone reading the database. Run this probe after every installation and after any
  token or chat change, and treat a `403` as "the supervisor blocked the bot", not as
  "delivered".

## Limits of this proof

- No Bot API delivery receipt per device: `message_id` + a reply or a screenshot is the
  strongest available evidence.
- A synthetic frame is a stand-in for a real violation frame; the delivery path is the
  same, the picture is not.
- The script writes the failure record to its own SQLite file by default
  (`evidence/alert-log-probe.db`), so a proof run cannot add rows to a live database.
