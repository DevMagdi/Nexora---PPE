"""Prove the serving installation can deliver an alert with no third-party credential.

Two questions, both answered against the environment the application is actually running with:

1. Does the application consider itself able to deliver? (`app.alerts.channels.delivery_state`,
   the same check `assert_delivery_configured` applies at startup in production.)
2. Does an alert actually arrive? One synthetic violation is posted through the application's
   own `WebhookHandler` to the loopback sink, and the sink's log has to contain it.

This is not a substitute for the alert pipeline's own tests: it proves the channel, not the
violation logic.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from app.alerts.channels import delivery_state
from app.alerts.webhook_handler import WebhookHandler, aclose_shared_client
from app.core.config import settings
from app.core.violation_checker import ViolationEvent

SENTINEL_CAMERA_ID = 4242


async def main() -> int:
    state = delivery_state()
    print(json.dumps({"delivery": state}, ensure_ascii=False))
    if not state["can_deliver"]:
        print("the application cannot deliver an alert", file=sys.stderr)
        return 1
    if state["configured_channels"] != ["webhook"]:
        print(
            "expected the webhook channel alone, got "
            f"{state['configured_channels']} (a third-party credential is configured)",
            file=sys.stderr,
        )
        return 1

    log_path = Path(os.environ["WEBHOOK_SINK_LOG"]).resolve()
    before = log_path.read_text(encoding="utf-8").count("\n") if log_path.exists() else 0

    event = ViolationEvent(
        camera_id=SENTINEL_CAMERA_ID,
        violation_type="NO-Hardhat",
        confidence=0.93,
        frame_path="camera_4242/ci-alert.jpg",
    )
    try:
        delivered = await WebhookHandler(settings.WEBHOOK_URL).send(event)
    finally:
        await aclose_shared_client()
    if not delivered:
        print("the webhook handler reported a failed delivery", file=sys.stderr)
        return 1

    lines = log_path.read_text(encoding="utf-8").splitlines() if log_path.exists() else []
    received = [json.loads(line) for line in lines[before:] if line.strip()]
    match = [
        item for item in received if item.get("payload", {}).get("camera_id") == SENTINEL_CAMERA_ID
    ]
    if not match:
        print(f"the sink at {log_path} did not record the alert", file=sys.stderr)
        return 1
    print(json.dumps({"alert_delivered": match[-1]["payload"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
