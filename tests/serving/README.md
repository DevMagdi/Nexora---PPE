# The serving stage's fixtures

`scripts/ci.sh serving` starts the real application against a real PostgreSQL, serves the real
console from it, and drives the browser suite through the real API. Three things that a client
installation has and a CI runner does not are answered here, and nothing else lives in this
directory.

## `ppe_ci_stub.onnx` — the checkpoint, for CI only

Built by `build_stub_onnx.py`, a few hundred bytes. The application fails closed without a
checkpoint, and the approved `Model/ppe.pt` is a deployment artifact that is not in this
repository and must not be downloaded in CI. This stub is a hand-built ONNX graph with the
exported detector's input and output shape, generated into `.serving/` on every run. What the
serving stage proves with it is that onnxruntime opens a checkpoint and that the class contract
in `app/core/detector.py` accepts it, so the process starts and serves with a detector in place.

It is **not** a detector and carries **no accuracy**: it reads no pixels, it was never trained,
and it is not the approved weight. No frame is pushed through it in CI, so inference quality is
not exercised, and the stage's own output says so. It is deliberately **unpinned**:
`PPE_MODEL_SHA256` is never set for it, because that pin guards the real artifact, and nothing
checks the stub's bytes - it is regenerated from the committed script every run. It is not on
any path a site installs from.

## `seed.py` — the accounts the real-API specs sign in as

`frontend/tests/e2e/users-real.spec.ts` and `users-catalogue.spec.ts` address accounts by id and
one of them signs in with a literal password. That is a fixture contract, so the stage seeds it
from here: site `مصنع اختبار حقيقي`, user 1 `site.admin` (admin, no forced password change),
user 2 `line.supervisor` (supervisor, no site scope). It is deterministic, idempotent, and
asserts the ids the specs address. It is **not** the demo dataset and makes no claim to be: it
is the smallest set of rows those specs need.

## `webhook_sink.py` and `check_alert_channel.py` — the alert channel

A production installation refuses to start when no alert can reach anybody
(`app/alerts/channels.py`). The stage starts `webhook_sink.py` on the loopback interface and
points `WEBHOOK_URL` at it, so the serving process starts in `APP_ENV=prod` with no Telegram,
WhatsApp, SMTP or Slack credential anywhere. `check_alert_channel.py` then posts one synthetic
alert through the application's own `WebhookHandler` and asserts the sink recorded it.

## `../../.serving/`

The stage's scratch directory: the generated environment file, the self-signed certificate, the
built console's runtime paths, the Playwright storage state and the logs. Git-ignored, removed
at the start of every run.
