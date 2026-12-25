from __future__ import annotations

import asyncio

from app.alerts.base import AlertHandler
from app.alerts.reasons import HANDLER_RAISED, REASON_CODES, code_for
from app.core.log_redaction import redact
from app.core.logging import get_logger
from app.core.violation_checker import ViolationEvent
from app.db.repository import record_alert_log

logger = get_logger(__name__)

# How many delivered pairs the process remembers for duplicate suppression. The database keeps
# the record; this only stops a second send inside one process, so it is bounded and cheap.
_DEDUPE_LIMIT = 10_000


class AlertDispatcher:
    """
    بيوزّع الـ ViolationEvent على الـ handlers المفعّلة، وبيسجّل نتيجة كل محاولة
    (نجاح/فشل + سببها) في جدول alert_log — عشان تقدر بعدين ترجع تشوف ليه ايميل
    معين فشل بالظبط من غير ما تفتش في ملفات اللوج.

    محاولة واحدة لكل قناة في المرة الواحدة: التكرار والانتظار بين المحاولات مسؤولية
    الـ outbox (app/alerts/outbox.py)، اللي بيسجّل التنبيه في الداتابيز قبل الإرسال
    فمفيش تنبيه يضيع لو القناة بطيئة أو العملية اتقفلت.
    """

    def __init__(self, handlers: list[AlertHandler]) -> None:
        self.handlers = handlers
        # (violation id, handler type) pairs that were already delivered. A retry of the same
        # violation - a duplicate enqueue, a re-delivery inside the worker - must not ring the
        # supervisor's phone twice for one event.
        self._delivered: set[tuple[int, str, int]] = set()

    def reset_dedupe(self) -> None:
        """Forget what was delivered. Used by tests that need a clean window."""
        self._delivered.clear()

    @property
    def channels(self) -> list[str]:
        """The channels an alert goes to, one per handler, in the order they are configured."""
        return [handler.handler_type for handler in self.handlers]

    def handler_for(self, channel: str) -> AlertHandler | None:
        """The live handler that carries a channel, for a row written by another process."""
        for handler in self.handlers:
            if handler.handler_type == channel:
                return handler
        return None

    @staticmethod
    def _key(violation_id: int | None, handler: AlertHandler) -> tuple[int, str, int] | None:
        """The identity of one alert: this violation, this channel, this handler.

        The handler instance is part of the key on purpose: two handlers of the same type are
        two channels (a site's two email recipients, or a test's two fakes), and suppressing
        the second because the first succeeded would be a different bug.
        """
        if violation_id is None:
            return None
        return (violation_id, handler.handler_type, id(handler))

    def already_delivered(self, violation_id: int | None, handler: AlertHandler) -> bool:
        key = self._key(violation_id, handler)
        return key is not None and key in self._delivered

    def _remember(self, violation_id: int | None, handler: AlertHandler) -> None:
        key = self._key(violation_id, handler)
        if key is None:
            return
        if len(self._delivered) >= _DEDUPE_LIMIT:
            self._delivered.clear()
        self._delivered.add(key)

    async def deliver_once(
        self, handler: AlertHandler, violation: ViolationEvent
    ) -> tuple[bool, str | None, str | None]:
        """One attempt on one channel, recorded in alert_log.

        Returns (delivered, reason code, the handler's own sentence). Whether to try again, and
        how long to wait first, belongs to the outbox row that asked for this attempt.
        """
        violation_id = getattr(violation, "violation_id", None)
        if self.already_delivered(violation_id, handler):
            logger.info(
                "Handler %s already delivered violation %s; not sending it twice",
                handler.handler_type,
                violation_id,
            )
            return True, None, None

        reason: str | None = None
        detail: str | None = None
        try:
            delivered = await handler.send(violation)
        except Exception as exc:
            delivered = False
            reason = HANDLER_RAISED
            detail = f"{type(exc).__name__}: {exc}"
            own = getattr(handler, "last_error", None)
            if own:
                detail = f"{detail} ({own})"
            logger.error(
                "Handler %s raised (%s)", handler.handler_type, type(exc).__name__
            )
        else:
            if not delivered:
                detail = getattr(handler, "last_error_detail", None) or getattr(
                    handler, "last_error", None
                )
                reported = getattr(handler, "last_error_code", None)
                reason = reported if reported in REASON_CODES else code_for(detail)
                logger.warning("Handler %s reported failure: %s", handler.handler_type, reason)

        # A handler's own words can carry a token, a bot URL or camera credentials: the row
        # is stored after the same redaction the log goes through, because a stored failure
        # is read by people and copied into reports.
        await record_alert_log(
            violation_id=violation_id,
            handler_type=handler.handler_type,
            success=delivered,
            error_msg=reason,
            error_detail=redact(detail) if detail else detail,
        )
        if delivered:
            self._remember(violation_id, handler)
        return delivered, reason, detail

    async def dispatch(self, violation: ViolationEvent) -> None:
        """Send one violation to every channel now, in parallel, one attempt each."""
        if not self.handlers:
            return

        results = await asyncio.gather(
            *[self.deliver_once(handler, violation) for handler in self.handlers],
            return_exceptions=True,
        )
        for handler, result in zip(self.handlers, results, strict=False):
            if isinstance(result, Exception):
                logger.error("Handler %s raised (%s)", handler.handler_type, type(result).__name__)
