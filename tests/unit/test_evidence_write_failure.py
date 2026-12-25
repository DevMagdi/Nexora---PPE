"""A frame that cannot be written must not take the violation with it.

A full disk or a permissions mistake on the frames directory is a real site failure. The event
is still real: somebody was standing in the zone without a helmet. Dropping it makes a dangerous
site read as a safe one, which is the worst outcome the product can produce. So the violation is
saved, the alert goes out saying it has no picture, and the failure summary shows the lost frame.
"""

from __future__ import annotations

import os

import pytest

from app.alerts.reasons import EVIDENCE_NOT_SAVED
from app.camera import manager as manager_module
from app.core.violation_checker import ViolationEvent


@pytest.mark.asyncio
async def test_a_violation_survives_an_unwritable_evidence_directory(tmp_path, monkeypatch) -> None:
    frames = tmp_path / "violation_frames"
    frames.mkdir()
    os.chmod(frames, 0o500)

    monkeypatch.setattr(manager_module.settings, "FRAMES_DIR", str(frames), raising=False)
    monkeypatch.setattr(manager_module.settings, "ALERT_DISPLAY_SECONDS", 5, raising=False)

    saved: list = []
    dispatched: list = []
    logged: list = []

    async def fake_save(violation, *, alert_channels=()):
        saved.append(violation)
        return 7

    async def fake_log(**kwargs):
        logged.append(kwargs)

    class _Outbox:
        """The alert is owed the moment the row is written: the worker is woken, not handed it."""

        def channels(self):
            return []

        def wake(self):
            dispatched.append(None)

    monkeypatch.setattr(manager_module, "save_violation", fake_save)
    monkeypatch.setattr(manager_module, "record_alert_log", fake_log)

    class _Entry:
        camera_id = 5
        alert_sent_until = 0.0

    violation = ViolationEvent(camera_id=5, violation_type="NO-Hardhat", confidence=0.8)
    try:
        manager = object.__new__(manager_module.CameraManager)
        manager._alert_outbox = _Outbox()
        # No worker task to start: this test drives one pass of the frame handler.
        manager._ensure_alert_worker = lambda: None
        await manager_module.CameraManager._handle_violations(
            manager, _Entry(), [violation], frame=None
        )
    finally:
        os.chmod(frames, 0o700)

    # The row exists, the alert went out, and the picture is honestly absent.
    assert saved and saved[0].violation_id == 7
    # The alert was owed the moment the row was written, and the event says it arrives without
    # its picture.
    assert dispatched
    assert saved[0].frame_path is None
    assert saved[0].reason == EVIDENCE_NOT_SAVED
    # And the failure summary has a row that says why the alert has no picture.
    assert any(
        row.get("handler_type") == "evidence"
        and row.get("success") is False
        and row.get("error_msg") == EVIDENCE_NOT_SAVED
        for row in logged
    )
