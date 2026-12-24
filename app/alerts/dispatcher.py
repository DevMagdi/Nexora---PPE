from __future__ import annotations

import asyncio

from app.alerts.base import AlertHandler
from app.alerts.reasons import HANDLER_RAISED, REASON_CODES, code_for
from app.core.log_redaction import redact
from app.core.logging import get_logger
from app.core.violation_checker import ViolationEvent
from app.db.repository import record_alert_log

logger = get_logger(__name__)


class AlertDispatcher:
    """
    بيوزّع الـ ViolationEvent على كل الـ handlers المفعّلة بالتوازي،
    وبيسجّل نتيجة كل محاولة (نجاح/فشل + رسالة الخطأ لو فيه) في جدول
    alert_log تلقائيًا — عشان تقدر بعدين ترجع تشوف ليه إيميل معين
    فشل بالظبط من غير ما تفتش في ملفات اللوج.
    """

    def __init__(self, handlers: list[AlertHandler]) -> None:
        self.handlers = handlers

    async def dispatch(self, violation: ViolationEvent) -> None:
        if not self.handlers:
            return

        results = await asyncio.gather(
            *[self._run(h, violation) for h in self.handlers],
            return_exceptions=True,
        )
        for handler, result in zip(self.handlers, results, strict=False):
            if isinstance(result, Exception):
                logger.error("Handler %s raised (%s)", handler.handler_type, type(result).__name__)

    async def _run(self, handler: AlertHandler, violation: ViolationEvent) -> bool:
        error_msg: str | None = None
        error_detail: str | None = None
        try:
            success = await handler.send(violation)
            if not success:
                # The handler's own reason, when it has one. "See the logs" is not an answer
                # a supervisor can act on, and it is the only thing this row used to say.
                # The handler's own code when it has one, and the sentence beside it. The code is
                # checked against the agreed set: a handler that invents one gets handler_failed
                # rather than a string the screen cannot translate.
                error_detail = getattr(handler, "last_error_detail", None) or getattr(
                    handler, "last_error", None
                )
                reported = getattr(handler, "last_error_code", None)
                error_msg = reported if reported in REASON_CODES else code_for(error_detail)
                logger.warning("Handler %s reported failure: %s", handler.handler_type, error_msg)
        except Exception as exc:
            success = False
            error_msg = HANDLER_RAISED
            error_detail = f"{type(exc).__name__}: {exc}"
            reason = getattr(handler, "last_error", None)
            if reason:
                error_detail = f"{error_detail} ({reason})"
            logger.error("Handler %s raised (%s)", handler.handler_type, type(exc).__name__)

        # A handler's own words can carry a token, a bot URL or camera credentials: the row
        # is stored after the same redaction the log goes through, because a stored failure
        # is read by people and copied into reports.
        await record_alert_log(
            violation_id=violation.violation_id,
            handler_type=handler.handler_type,
            success=success,
            error_msg=error_msg,
            error_detail=redact(error_detail) if error_detail else error_detail,
        )
        return success
