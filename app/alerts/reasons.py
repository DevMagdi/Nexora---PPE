"""Why an alert did not go out, as a code a screen can translate.

The handler knows its own failure in its own words, usually English, usually written for a
developer. A plant supervisor reading an Arabic screen cannot act on "24 hours passed and no
approved template in this language", and a raw key would be worse. So the reason is stored as a
code, the handler's own sentence is kept beside it for whoever needs the detail, and the screen
owns the Arabic.
"""

from __future__ import annotations

NO_TEMPLATE_FOR_LANGUAGE = "no_template_for_language"
TEMPLATE_NOT_APPROVED = "template_not_approved"
OUTSIDE_SERVICE_WINDOW = "outside_service_window"
CHAT_NOT_FOUND = "chat_not_found"
AUTH_FAILED = "auth_failed"
RATE_LIMITED = "rate_limited"
MEDIA_TOO_LARGE = "media_too_large"
NETWORK_ERROR = "network_error"
NOT_CONFIGURED = "not_configured"
# Four that a supervisor acts on differently from each other: a paused template is a content
# rewrite, a payload mismatch is a variable fix, an unreachable recipient is a wrong number, and a
# restricted account is a payment or an appeal. Collapsing them into handler_failed would send
# somebody to the wrong place.
TEMPLATE_MISMATCH = "template_mismatch"
TEMPLATE_PAUSED = "template_paused"
RECIPIENT_UNREACHABLE = "recipient_unreachable"
ACCOUNT_RESTRICTED = "account_restricted"
HANDLER_RAISED = "handler_raised"
HANDLER_FAILED = "handler_failed"
# Not the channel's fault, and still a reason a person must be able to read: the violation row
# itself failed to save, or the alert queue was full and the alert was dropped.
PERSIST_FAILED = "violation_not_saved"
# The violation was saved but its evidence frame was not: a full disk, a permissions mistake on
# the frames directory. The alert still goes out, and it says it arrives without a picture.
EVIDENCE_NOT_SAVED = "evidence_not_saved"
QUEUE_FULL = "alert_queue_full"

REASON_CODES: tuple[str, ...] = (
    NO_TEMPLATE_FOR_LANGUAGE,
    TEMPLATE_NOT_APPROVED,
    OUTSIDE_SERVICE_WINDOW,
    CHAT_NOT_FOUND,
    AUTH_FAILED,
    RATE_LIMITED,
    MEDIA_TOO_LARGE,
    NETWORK_ERROR,
    NOT_CONFIGURED,
    TEMPLATE_MISMATCH,
    TEMPLATE_PAUSED,
    RECIPIENT_UNREACHABLE,
    ACCOUNT_RESTRICTED,
    HANDLER_RAISED,
    HANDLER_FAILED,
    PERSIST_FAILED,
    EVIDENCE_NOT_SAVED,
    QUEUE_FULL,
)

# Checked in order, first match wins. The phrases are what the handlers actually say; a reason
# that matches nothing becomes handler_failed with its own text kept as detail, so a new
# failure mode shows up as an honest unknown rather than as a raw English sentence on an
# Arabic screen.
_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (NO_TEMPLATE_FOR_LANGUAGE, ("no approved template", "template", "language")),
    (OUTSIDE_SERVICE_WINDOW, ("24 hour", "service window", "outside the window")),
    # Before the generic template pattern: a paused template is a content fix, an unapproved one
    # is a submission, and the two send a person to different places.
    (TEMPLATE_PAUSED, ("paused",)),
    (TEMPLATE_NOT_APPROVED, ("template",)),
    (CHAT_NOT_FOUND, ("chat not found", "chat_id", "recipient not found")),
    (AUTH_FAILED, ("unauthorized", "forbidden", "401", "403", "invalid token", "auth")),
    (RATE_LIMITED, ("rate limit", "too many requests", "429", "retry later")),
    (MEDIA_TOO_LARGE, ("too large", "file size", "media size")),
    (NETWORK_ERROR, ("timeout", "timed out", "connect", "network", "unreachable", "ssl")),
    (NOT_CONFIGURED, ("not configured", "missing", "skipping alert")),
)


def code_for(detail: str | None) -> str:
    """The code for a handler's own sentence."""
    if not detail:
        return HANDLER_FAILED
    text = detail.casefold()
    if "no approved template" in text:
        return NO_TEMPLATE_FOR_LANGUAGE
    for code, phrases in _PATTERNS:
        if code == NO_TEMPLATE_FOR_LANGUAGE:
            # This one needs both halves of the sentence, not either.
            if all(phrase in text for phrase in ("template", "language")):
                return code
            continue
        if any(phrase in text for phrase in phrases):
            return code
    return HANDLER_FAILED


__all__ = [
    "ACCOUNT_RESTRICTED",
    "AUTH_FAILED",
    "CHAT_NOT_FOUND",
    "HANDLER_FAILED",
    "HANDLER_RAISED",
    "MEDIA_TOO_LARGE",
    "NETWORK_ERROR",
    "NOT_CONFIGURED",
    "NO_TEMPLATE_FOR_LANGUAGE",
    "OUTSIDE_SERVICE_WINDOW",
    "PERSIST_FAILED",
    "QUEUE_FULL",
    "RATE_LIMITED",
    "REASON_CODES",
    "RECIPIENT_UNREACHABLE",
    "TEMPLATE_MISMATCH",
    "TEMPLATE_PAUSED",
    "TEMPLATE_NOT_APPROVED",
    "code_for",
]
