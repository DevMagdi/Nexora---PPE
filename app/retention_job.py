"""The retention the product promises, and the one thing that makes it safe to run.

A site's record is kept for as long as its retention setting says. The setting is written
through dual control - one account asks, a different one approves - and this module is the only
thing that deletes because of it.

Two rules hold the whole thing up:

* **Inert without an approval.** A setting row that carries no approver is not acted on. The
  sweep still runs, still says what it would have done, and deletes nothing. A stored change
  nobody approved must never be able to erase a client's evidence.
* **Sealed evidence outranks the schedule.** ``evidence_locked_days`` is the period evidence is
  sealed for. A violation whose evidence is still sealed is not swept, however old the
  ``violations_days`` setting says it is; the sweep picks it up once the seal has run out.
* **A frame and its row expire together.** The row is what makes the picture evidence; deleting
  the file first leaves a violation that points at nothing, and deleting the row first leaves an
  unaccounted file. Each batch removes both, and the audit row names the setting, the approver,
  the cutoff and the count.

Nothing here deletes anything younger than the setting's `violations_days`, and a site with no
setting of its own follows the installation default, which is itself subject to the same rule.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, true

from app.core.config import settings
from app.core.logging import get_logger
from app.db.audit import add_audit_event
from app.db.models import Camera, RetentionSetting, Violation, utc_now

logger = get_logger(__name__)

# One batch is one transaction and one audit row: small enough that a crash loses little, large
# enough that a year of history does not become a million round trips.
BATCH_SIZE = 200
_FRAME_SUFFIXES = (".jpg", ".jpeg", ".png")


def _frame_file(frame_path: str | None, frames_dir: Path) -> Path | None:
    """The file a violation row points at, when it is a frame inside the frames directory.

    The path comes from a database column, so it is treated as untrusted: anything that
    resolves outside the frames directory, or that is not one of the shapes the writer
    produces, is left alone and reported rather than unlinked.
    """
    if not frame_path:
        return None
    candidate = (frames_dir / frame_path).resolve()
    try:
        candidate.relative_to(frames_dir.resolve())
    except ValueError:
        return None
    if candidate.suffix.lower() not in _FRAME_SUFFIXES:
        return None
    if not candidate.is_file():
        return None
    return candidate


async def _sweep_setting(
    session,
    setting: RetentionSetting,
    site_ids: list[int],
    *,
    now: datetime,
    frames_dir: Path,
) -> dict:
    """Delete what one setting covers, in batches, and say what happened."""
    if setting.approved_by is None:
        # Deliberately inert. The log line is the answer to "why is nothing being deleted".
        logger.info(
            "Retention: setting %s (site %s, violations_days=%d) has no approval; "
            "nothing is deleted for it",
            setting.id,
            setting.site_id,
            setting.violations_days,
        )
        return {
            "setting_id": setting.id,
            "site_ids": site_ids,
            "approved": False,
            "deleted": 0,
            "frames_removed": 0,
            "reason": "no approval",
        }

    cutoff = now - timedelta(days=setting.violations_days)
    # The seal is measured from the violation itself, and it is the longer of the two when the
    # retention setting asks for less: a record sealed for seven years is not deleted after
    # three because somebody shortened the retention.
    sealed_until = now - timedelta(days=setting.evidence_locked_days)
    effective_cutoff = min(cutoff, sealed_until)
    held_by_lock = int(
        await session.scalar(
            select(func.count(Violation.id))
            .join(Camera, Camera.id == Violation.camera_id)
            .where(
                Camera.site_id.in_(site_ids),
                Violation.timestamp < cutoff,
                Violation.timestamp >= effective_cutoff,
            )
        )
        or 0
    )
    if held_by_lock:
        logger.info(
            "Retention: %d violation(s) for site(s) %s are still sealed for another %.0f day(s); "
            "left in place",
            held_by_lock,
            site_ids,
            max(0.0, (effective_cutoff - cutoff).total_seconds() / 86400),
        )
    deleted = 0
    frames_removed = 0
    batches = 0
    # Rows this pass refuses to delete (a picture it cannot account for) must be excluded from
    # the next batch, or the same row is selected again and the loop never ends.
    skipped: set[int] = set()
    while True:
        rows = (
            (
                await session.execute(
                    select(Violation)
                    .join(Camera, Camera.id == Violation.camera_id)
                    .where(
                        Camera.site_id.in_(site_ids),
                        Violation.timestamp < effective_cutoff,
                        Violation.id.notin_(skipped) if skipped else true(),
                    )
                    .order_by(Violation.timestamp)
                    .limit(BATCH_SIZE)
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            break
        batches += 1
        for violation in rows:
            frame = _frame_file(violation.frame_path, frames_dir)
            if violation.frame_path and frame is None:
                # A row that names a picture we cannot find or do not own is left alone and
                # reported: deleting it would destroy the only pointer to evidence that may
                # still exist somewhere.
                logger.warning(
                    "Retention: violation %s names a frame outside the frames directory "
                    "or one that is already gone (%r); left in place for an operator",
                    violation.id,
                    violation.frame_path,
                )
                skipped.add(violation.id)
                continue
            if frame is not None:
                try:
                    frame.unlink()
                    frames_removed += 1
                except OSError as exc:
                    # The row stays: an unremovable picture is a smaller problem than a
                    # violation that disappears while its evidence is still on disk.
                    logger.warning(
                        "Retention: could not remove frame for violation %s (%s)",
                        violation.id,
                        type(exc).__name__,
                    )
                    skipped.add(violation.id)
                    continue
            await session.delete(violation)
            deleted += 1
        await add_audit_event(
            session,
            "retention.deleted",
            actor_user_id=setting.approved_by,
            target_type="retention",
            target_id=str(setting.site_id),
            details={
                "setting_id": setting.id,
                "approval_id": setting.approval_id,
                "approved_by": setting.approved_by,
                "site_ids": site_ids,
                "cutoff": effective_cutoff.isoformat(),
                "violations_days": setting.violations_days,
                "evidence_locked_days": setting.evidence_locked_days,
                "held_by_lock": held_by_lock,
                "count": len(rows),
                "batch": batches,
            },
        )
        await session.commit()
        if not deleted:
            # Nothing in this batch could be removed; another pass would select the same rows.
            logger.info(
                "Retention: %d row(s) for site(s) %s could not be deleted and are left for an "
                "operator",
                len(rows),
                site_ids,
            )
            break
        logger.info(
            "Retention: deleted %d violation(s) older than %s for site(s) %s (batch %d)",
            len(rows),
            cutoff.date().isoformat(),
            site_ids,
            batches,
        )
    return {
        "setting_id": setting.id,
        "site_ids": site_ids,
        "approved": True,
        "cutoff": effective_cutoff.isoformat(),
        "held_by_lock": held_by_lock,
        "deleted": deleted,
        "frames_removed": frames_removed,
        "batches": batches,
    }


async def sweep_once(
    *, now: datetime | None = None, session=None, session_factory=None, frames_dir=None
) -> list[dict]:
    """Run one retention pass and return a per-setting report.

    Exposed as a function so the tests and an operator can run exactly one pass, and so the
    scheduler holds no state of its own.
    """
    from app.db.session import AsyncSessionLocal

    factory = session_factory or AsyncSessionLocal
    moment = now or utc_now()
    directory = Path(frames_dir or settings.FRAMES_DIR)

    if session is not None:
        return await _sweep_all(session, moment=moment, directory=directory)
    async with factory() as opened:
        return await _sweep_all(opened, moment=moment, directory=directory)


async def _sweep_all(session, *, moment: datetime, directory: Path) -> list[dict]:
    """One pass over every stored setting, site by site."""
    from app.db.models import Site

    report: list[dict] = []
    rows = (await session.execute(select(RetentionSetting))).scalars().all()
    if not rows:
        logger.info("Retention: no setting is stored; nothing is deleted")
        return report
    sites = (await session.execute(select(Site.id))).scalars().all()
    per_site = {row.site_id: row for row in rows if row.site_id is not None}
    default = per_site.pop(None, None)
    for site_id, setting in sorted(per_site.items()):
        report.append(
            await _sweep_setting(session, setting, [site_id], now=moment, frames_dir=directory)
        )
    # A site with no setting of its own follows the installation default, which is itself
    # subject to the same approval rule.
    uncovered = [site_id for site_id in sites if site_id not in per_site]
    if default is not None and uncovered:
        report.append(
            await _sweep_setting(session, default, uncovered, now=moment, frames_dir=directory)
        )
    return report


async def sweep_loop() -> None:
    """The scheduler. Runs the pass, sleeps, repeats, and never dies on one bad pass."""
    interval = max(settings.RETENTION_SWEEP_INTERVAL_HOURS, 0.0) * 3600
    while True:
        if settings.RETENTION_SWEEP_ENABLED and interval > 0:
            try:
                report = await sweep_once()
                removed = sum(item["deleted"] for item in report)
                if removed:
                    logger.info("Retention pass finished: %d violation(s) deleted", removed)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # a failed pass must not stop the next one
                logger.warning("Retention pass failed (%s)", type(exc).__name__)
        await asyncio.sleep(interval or 3600)
