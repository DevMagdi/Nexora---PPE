from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ViolationResponse(BaseModel):
    id: int
    camera_id: int
    violation_type: str
    zone: str | None = None
    # True when the row carries no zone: a camera with no polygon drawn, or a detection that fell
    # outside every polygon. It is still a real record at this site and every zone-scoped account
    # there sees it, so the console labels it "outside the zones" instead of leaving a blank cell
    # that reads as missing data.
    outside_zones: bool = False
    # Whether the account that asked may close this row, from the server's own close rule. None
    # means the route did not ask on the caller's behalf.
    closeable: bool | None = None
    confidence: float
    timestamp: datetime
    resolved_at: datetime | None = None
    is_resolved: bool = False
    frame_path: str | None
    frame_url: str | None = None

    # --- the closure lifecycle -------------------------------------------------------------
    # ``status`` is derived on the server from the two timestamps below, never stored: the
    # console reads one field and the record cannot contradict itself.
    status: str = "open"
    severity: str
    due_at: datetime | None = None
    is_overdue: bool = False
    minutes_overdue: int = 0
    acknowledged_at: datetime | None = None
    acknowledged_by: int | None = None
    acknowledged_by_name: str | None = None
    owner_user_id: int | None = None
    owner_name: str | None = None
    responsible_role: str
    responsible_role_label: str | None = None
    escalated_at: datetime | None = None
    escalated_to_role: str | None = None
    escalated_to_role_label: str | None = None
    closed_by: int | None = None
    closed_by_name: str | None = None
    action_taken: str | None = None
    closure_evidence: str | None = None

    # --- the reopen ------------------------------------------------------------------------
    # A reopened row is open again, so ``status`` cannot say it has already been round once,
    # who sent it back, or why. The closure it lifted is kept in ``closure_history`` rather
    # than erased, so a row that was closed twice still names both closures.
    reopened_at: datetime | None = None
    reopened_by: int | None = None
    reopened_by_name: str | None = None
    reopen_reason: str | None = None
    # The shape is the model's own (app/db/models.py): one entry per closure lifted, carrying
    # the closure's fields and the reopen that started the next cycle. Left as stored rather
    # than reshaped here, so the API cannot invent a history the database does not hold.
    closure_history: list[dict] = Field(default_factory=list)

    # How many alerts the repeat rules held back for this record: the violation fired and
    # nobody was told. Zero is a measured zero; None means this response did not measure it
    # (the list and the detail read always do), so a screen can tell "none held back" from
    # "not asked".
    suppressed_alerts: int | None = None

    model_config = {"from_attributes": True}


class ViolationListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[ViolationResponse]


class ViolationReopenRequest(BaseModel):
    """Reopening a closed violation requires a reason, in words.

    A reopen is a statement that the closure was wrong or incomplete. Without the sentence, the
    record says an incident went backwards for no stated reason, which is worse than leaving it
    closed.
    """

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason_is_words(cls, value: str) -> str:
        """Three characters of whitespace are not a reason, however long they are.

        The same rule the closure's action gets: the field's minimum length counts characters,
        and a reason of spaces passes that count while saying nothing. What is stored is the
        collapsed sentence, so the record cannot hold the padding either.
        """
        stripped = " ".join(str(value).split())
        if len(stripped) < 3:
            raise ValueError(
                "Say why it is being reopened; a reopen needs a reason of at least 3 characters"
            )
        return stripped


class ViolationCloseRequest(BaseModel):
    """What closing a violation requires: an action, in words, and optionally the evidence.

    The action is required and is not a formality. "Resolved" with no sentence is the state the
    product is trying to stop being possible: a record that says a hazard was handled but not
    what was done cannot be audited, taught from, or argued with when the same hazard recurs.
    """

    action: str = Field(min_length=3, max_length=500)
    # What the closer checked to know it was handled. Offered, not required: a supervisor on a
    # phone may only have the sentence, and a field they invent text for is worse than no field.
    evidence: str | None = Field(default=None, max_length=1000)
    # Why it was closed this way or this late. Optional; it lands in the audit trail.
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("action")
    @classmethod
    def _action_is_words(cls, value: str) -> str:
        stripped = " ".join(str(value).split())
        if len(stripped) < 3:
            raise ValueError(
                "Say what was done; a closure needs an action of at least 3 characters"
            )
        return stripped

    @field_validator("evidence", "reason")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = " ".join(str(value).split())
        return stripped or None


class ViolationQueueResponse(BaseModel):
    """What a supervisor's screen needs: what is open, what is late, and what is theirs.

    Counts are exact and come from their own aggregate queries; the lists beside them are a
    page of examples. A screen that counted its own list would say "3 overdue" while the
    dashboard beside it said "11", and the person reading both stops trusting the pair.
    """

    now: datetime
    counts: dict[str, int]
    overdue: list[ViolationResponse]
    waiting_on_me: list[ViolationResponse]
    open: list[ViolationResponse]
    # Late, open, and already at the top of the site chain: the site administrator's own queue,
    # because the escalation has nobody above to hand them to.
    stranded: list[ViolationResponse] = []
    # Past due with nobody above them: the escalation has nowhere to go, which is a
    # configuration error at the site rather than anybody's queue.
    blocked: list[ViolationResponse] = []
    # Acknowledged, still open, past due: somebody took it and is not finishing it.
    acknowledged_overdue: list[ViolationResponse] = []
