from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.core.violation_lifecycle import (
    DEFAULT_SEVERITY,
    SEVERITIES,
    STARTING_ROLE,
    due_at_for,
    severity_for,
)


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ("
            "'platform_admin', 'site_admin', 'hse_manager', 'hse_officer', 'site_supervisor',"
            " 'viewer', 'auditor', 'portfolio_owner', 'contractor_admin', 'contractor_user',"
            " 'service_account'"
            ")",
            # The five legacy names the product used before the model was widened are not here:
            # 20261228 rewrote every row and 20261231 removed them from the constraint. roles.py
            # still resolves them, which is a migration aid for a restored dump, not an input
            # this database accepts.
            name="ck_users_role_allowed",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="viewer", nullable=False)
    # NULL keeps the historical behaviour: the account sees every site. A value
    # confines the account to that site's cameras, violations and evidence images.
    site_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # The second half of the scope for the roles that cannot exist without one: an HSE officer
    # or a contractor works in a zone, not across the whole plant.
    zone: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # The portfolio a portfolio owner answers for. Without it the role had a scope name and no
    # way to apply it, which read as "every site on the installation".
    portfolio: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    # Contractor accounts carry an end date, and the login refuses after it without anybody
    # having to remember to switch the account off.
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_failed_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The second factor: an encrypted TOTP seed, when it was confirmed, and the counter of
    # the last code accepted so a code cannot be used twice inside its window.
    totp_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    totp_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    totp_last_counter: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class UserSession(Base):
    """One signed-in device.

    A session exists so that revoking one device does not sign out the rest of the site: the
    access and media tokens minted for it carry its id, and a revoked session's tokens stop
    being accepted on the next request.
    """

    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # "access" is a signed-in device. "totp_setup" is the short-lived row that exists between
    # a correct password and a confirmed authenticator: only the enrolment route accepts it,
    # and it expires on its own.
    kind: Mapped[str] = mapped_column(String(20), default="access", nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    # Bumped at most once a minute by the authentication dependency; the session list shows
    # it so a person can recognise a device they are not using.
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(200), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    actor_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    target_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # The site this action happened on, written at append time. ``details`` carried it for
    # most actions, but a JSON key is not a column: it cannot be indexed or filtered honestly,
    # and a reader had to trust that every writer remembered the key. NULL means the action was
    # installation-wide (a platform login) or predates the column.
    site_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # The chain: this row's seal, and the seal of the row before it.
    prev_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entry_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False, index=True
    )


class AuditChainHead(Base):
    """The one row every audit writer locks before appending.

    Serialising on a database row is what keeps the chain from forking: two requests that
    write at the same instant queue on this row, and each chains onto the other's entry.
    """

    __tablename__ = "audit_chain_head"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AuditChainCheckpoint(Base):
    """An anchor outside the trail's own rows.

    The chain proves a row was not edited and that no row in the middle vanished, because each
    seal covers the one before it. It cannot prove the newest rows are still there: deleting the
    tail leaves a shorter chain that verifies from its own beginning. A checkpoint records how
    many sealed rows existed and the last seal; the verifier fails when the table is shorter, or
    when the seal at that position differs. The serving role may INSERT checkpoints and may not
    UPDATE or DELETE them, so deleting rows now also requires forging a checkpoint.
    """

    __tablename__ = "audit_chain_checkpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    last_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class Site(Base):
    __tablename__ = "sites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 200, not 100: a real Egyptian plant names itself with its trade name, its branch and its
    # governorate, and the demo's own first site is already 66 characters. A 100-character cap
    # is a limit a customer hits while entering their own site, not a limit on what a site is
    # called. The column and the request schema agree on 200.
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    location: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    # The portfolio this site belongs to. A portfolio owner's account carries the same key and
    # reads exactly the sites under it; NULL means the site is in no portfolio, so no owner
    # reads it through the portfolio rule.
    portfolio: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class Camera(Base):
    __tablename__ = "cameras"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    source_type: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # rtsp | rtsps | http_mjpeg | hls | file | usb
    source_uri: Mapped[str] = mapped_column(String(500), nullable=False)
    device_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    auth_mode: Mapped[str] = mapped_column(
        String(16), default="basic", server_default="basic", nullable=False
    )
    onvif_device_uri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # DVR channel fields. source_uri holds the exact RTSP URL those fields derive, so
    # every reader downstream still opens one URI and nothing has to know the vendor.
    dvr_vendor: Mapped[str | None] = mapped_column(String(20), nullable=True)
    dvr_channel: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dvr_stream: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # A small grayscale reference of the camera view, used to detect that the camera
    # was moved or knocked. A moved camera makes every drawn zone wrong.
    view_ref_jpeg: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    view_ref_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Set when a view change invalidates the zones; cleared only by a person confirming.
    zones_stale_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Encrypted username/password (see app/db/secret_box.py). source_uri never carries
    # userinfo; the credentials are merged into the URI only in memory, at open time.
    source_credentials_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    site_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("sites.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    enabled_classes: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # What this camera does when no work zone is drawn: "silent" (a new camera alerts
    # nowhere until somebody marks the work area) or "whole_frame" (grandfathered
    # cameras that predate zones; they keep alerting and the UI must say they are unzoned).
    zone_mode: Mapped[str] = mapped_column(
        String(16), default="silent", server_default="silent", nullable=False
    )
    # What this camera does with a PPE box that has no person box to anchor it to a zone:
    # "anchored" keeps the historical behaviour and is the default, so no site changes
    # behaviour without somebody choosing it; "unanchored" keeps the detection and flags it;
    # "off" does not apply the zones at all.
    zone_gate_mode: Mapped[str] = mapped_column(
        String(16), default="anchored", server_default="anchored", nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    violations: Mapped[list[Violation]] = relationship(
        "Violation",
        back_populates="camera",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    zones: Mapped[list[CameraZone]] = relationship(
        "CameraZone",
        back_populates="camera",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class CameraZone(Base):
    """A work, ignore or restricted area on one camera, with points normalized to the frame."""

    __tablename__ = "camera_zones"
    # The same constraint the migration chain carries. It lives here as well so a SQLite run
    # of the suite enforces it: without it, a restricted zone passed every unit test and
    # failed on PostgreSQL, which is exactly the gap this product cannot afford.
    __table_args__ = (
        CheckConstraint("kind IN ('work', 'ignore', 'restricted')", name="ck_camera_zones_kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    camera_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # work | ignore | restricted
    polygon: Mapped[list[list[float]]] = mapped_column(JSON, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="1", nullable=False
    )
    # When a restricted zone is armed. "always" is the shape every work and ignore zone has
    # and the shape every row written before this column existed keeps, so an older row is
    # armed rather than silently disarmed. The hours are read on the site's clock
    # (Africa/Cairo), the same clock every alert timestamp is rendered in.
    window_mode: Mapped[str] = mapped_column(
        String(10), default="always", server_default="always", nullable=False
    )
    # ISO weekdays, 1 (Monday) to 7 (Sunday). NULL for an always-on zone.
    window_days: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    window_start: Mapped[str | None] = mapped_column(String(5), nullable=True)  # HH:MM
    window_end: Mapped[str | None] = mapped_column(String(5), nullable=True)  # HH:MM
    # The vest colour this area allows, from the closed palette in app/core/vest_colour.py.
    # NULL means the authorisation layer is off for this zone and an entry is reported
    # plainly, exactly as before.
    vest_colour: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Degrees of hue either side of that colour that still count as the same colour.
    vest_tolerance_degrees: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    camera: Mapped[Camera] = relationship("Camera", back_populates="zones")


class Violation(Base):
    """One violation, from the frame that proves it to the person who closed it.

    The detection and alert paths write the first five columns and nothing else. Everything
    from ``severity`` down is the closure lifecycle (``app/core/violation_lifecycle.py``):
    what the site owes this event, who owes it, and what they did about it. The two halves
    meet at ``timestamp`` and never write each other's fields.
    """

    __tablename__ = "violations"
    __table_args__ = (
        CheckConstraint(
            "severity IN ('" + "', '".join(SEVERITIES) + "')",
            name="ck_violations_severity",
        ),
        # The overdue sweep asks "past due, not closed, not already escalated" every few
        # minutes for the life of the installation.
        Index("ix_violations_due_at", "due_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    camera_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False, index=True
    )
    violation_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    # The work zone the person stood in, captured at the moment of the violation. A row
    # without it cannot be shown on the dashboard with an area or defended in a report.
    zone: Mapped[str | None] = mapped_column(String(100), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    # Indexed: the frame cleanup asks whether a file on disk still has a row, in chunks.
    frame_path: Mapped[str | None] = mapped_column(String(500), nullable=True, index=True)
    # Indexed: every queue and dashboard count asks for the rows nobody has closed, and the
    # answer grows with the work outstanding rather than with the site's whole history.
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)

    # --- the closure lifecycle -----------------------------------------------------------
    # How serious the rule is, decided when the violation happened and kept: a site that
    # later changes its severity table must not silently move the due time of an incident
    # that is already three hours old.
    severity: Mapped[str] = mapped_column(
        String(16), default=DEFAULT_SEVERITY, server_default=DEFAULT_SEVERITY, nullable=False
    )
    # When the site owed this violation closed. NULL only on a row written before this
    # column existed and never backfilled; every reader derives it from severity and
    # timestamp in that case rather than treating it as "never due".
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Plain integers rather than foreign keys, like every other "who did it" column in this
    # schema (audit_logs keeps the FK, retention_settings.updated_by does not): the record of
    # who acted must survive an account being re-created, and accounts here are deactivated,
    # never deleted.
    acknowledged_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The person who owns it now. Set when somebody acknowledges or closes it; cleared when
    # the sweep moves it to the next role, because ownership that moved is not shared.
    owner_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # The role whose queue holds it, which is what the escalation moves. Kept separate from
    # the owner: a queue can belong to a role while the named person changes shift.
    responsible_role: Mapped[str] = mapped_column(
        String(20), default=STARTING_ROLE, server_default=STARTING_ROLE, nullable=False
    )
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    escalated_to_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    closed_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # What was done, in the closer's own words, and what they checked to know it was done.
    # The action is required by the route; the evidence is offered, because a supervisor on a
    # phone at the far end of a plant may only have the sentence.
    action_taken: Mapped[str | None] = mapped_column(Text, nullable=True)
    closure_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Reopening keeps the closure record instead of erasing it: each reopen appends the
    # closure it lifted to this list, then the live closure fields are cleared for the next
    # cycle. The audit row carries the same before/after.
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reopened_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reopen_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    closure_history: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    camera: Mapped[Camera] = relationship("Camera", back_populates="violations")
    alert_logs: Mapped[list[AlertLog]] = relationship(
        "AlertLog",
        back_populates="violation",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


@event.listens_for(Violation, "before_insert")
def _violation_is_born_with_a_due_time(mapper, connection, target: Violation) -> None:  # noqa: ANN001
    """Fill the lifecycle columns of a new violation, whoever inserted it.

    This is an insert-time listener rather than a line in the writer because there are three
    writers - the alert repository, the demo seed and the suite - and the detection path must
    not be edited to gain a due time. A violation written by any of them is born with the
    severity of its rule, the due time that severity implies, and the bottom of the site's
    chain as its owner; nothing downstream has to remember to set them.
    """
    if not target.severity:
        target.severity = severity_for(target.violation_type)
    if target.due_at is None:
        target.due_at = due_at_for(target.severity, target.timestamp or utc_now())
    if not target.responsible_role:
        target.responsible_role = STARTING_ROLE


class AlertLog(Base):
    __tablename__ = "alert_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    violation_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("violations.id", ondelete="CASCADE"), nullable=True
    )
    handler_type: Mapped[str] = mapped_column(String(50), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # A reason code the screen translates (app/alerts/reasons.py), never the handler's English.
    error_msg: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # The handler's own sentence, kept for the tooltip and the log, never shown as the reason.
    error_detail: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    violation: Mapped[Violation | None] = relationship("Violation", back_populates="alert_logs")


class AlertOutbox(Base):
    """An alert that is owed, written in the transaction that records its violation.

    One row per violation and channel: the same violation cannot owe the same channel twice,
    which is what makes a retry safe. ``status`` moves pending -> sending -> sent, or back to
    pending with a later ``next_attempt_at`` until ``attempts`` reaches ``max_attempts`` and the
    row is marked failed for good. A row that reached ``sent`` is never selected again.
    """

    __tablename__ = "alert_outbox"
    __table_args__ = (
        UniqueConstraint("violation_id", "channel", name="uq_alert_outbox_violation_channel"),
        CheckConstraint(
            "status IN ('pending', 'sending', 'sent', 'failed')", name="ck_alert_outbox_status"
        ),
        Index("ix_alert_outbox_due", "status", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    violation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("violations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    # Set while a worker is sending this row. A claim older than the lease is taken back, so a
    # process that died mid-send does not leave the alert owed forever.
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # A reason code the screen translates, and the handler's own sentence beside it.
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    last_error_detail: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    violation: Mapped[Violation] = relationship("Violation")


class AlertSoundSetting(Base):
    """One alert-sound choice, at exactly one scope.

    ``scope`` decides which columns are filled: a tenant default has no site and
    no camera, a site override has its site, a camera override has its camera.
    The check constraint enforces that shape so a half-filled row cannot be
    written, and the resolver (``app/core/alert_sounds.py``) walks camera → site
    → default → built-in.
    """

    __tablename__ = "alert_sound_settings"
    __table_args__ = (
        CheckConstraint("scope IN ('default', 'site', 'camera')", name="ck_alert_sound_scope"),
        CheckConstraint(
            "(scope = 'default' AND site_id IS NULL AND camera_id IS NULL)"
            " OR (scope = 'site' AND site_id IS NOT NULL AND camera_id IS NULL)"
            " OR (scope = 'camera' AND camera_id IS NOT NULL AND site_id IS NULL)",
            name="ck_alert_sound_target",
        ),
        UniqueConstraint(
            "scope", "site_id", "camera_id", "alert_type", name="uq_alert_sound_target"
        ),
        Index("ix_alert_sound_type", "alert_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(10), nullable=False)
    site_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("sites.id", ondelete="CASCADE"), nullable=True
    )
    camera_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=True
    )
    alert_type: Mapped[str] = mapped_column(String(50), nullable=False)
    sound: Mapped[str] = mapped_column(String(30), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, onupdate=utc_now, nullable=False
    )


class CameraHealthEvent(Base):
    """Something the supervisor must know about a camera, stated instead of silent.

    A dashboard that looks calm while the camera is blind is the worst failure this
    product can have, so every one of these is written down, shown on screen and sent
    to the supervisor's phone.
    """

    __tablename__ = "camera_health_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    camera_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # stream_interrupted | stream_lost | stream_restored | view_changed | view_confirmed |
    # clock_drift | low_resolution | frame_too_large
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # critical|warning|info
    message: Mapped[str] = mapped_column(String(500), nullable=False)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    camera: Mapped[Camera] = relationship("Camera")


class InferenceCounter(Base):
    """The shared model's counters, kept where a killed process cannot take them.

    ``completed`` and ``dropped`` used to live only in the worker's memory, so a restart
    started both at zero: the frames an outage cost were invisible afterwards, and a site
    reading the numbers could not tell a quiet day from a lost one. One row, updated in
    place every few seconds and on a clean stop, so the count survives the process.
    """

    __tablename__ = "inference_counters"

    # One row for the installation: this is the shared model's queue, not a per-camera figure.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    completed: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    dropped: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    # When counting began. Without it a total that survives restarts is a number with no
    # period attached to it, which is the same as no number at all.
    counted_since: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, onupdate=utc_now, nullable=False
    )


class ZoneGateDrop(Base):
    """PPE detections the work-zone gate discarded, counted so the drop is visible.

    A worker whose ground point falls outside every work zone raises nothing, and until now
    nothing anywhere said so: the camera looked calm and an operator could only conclude it
    saw nothing. One row per camera per minute, so a screen can say "37 dropped in the last
    hour" and the operator's next action is to look at their zone rather than at the camera.
    """

    __tablename__ = "zone_gate_drops"
    __table_args__ = (
        UniqueConstraint("camera_id", "bucket", name="uq_zone_gate_drops_camera_bucket"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    camera_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # The minute the drops happened in, UTC, truncated to the minute.
    bucket: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    dropped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    camera: Mapped[Camera] = relationship("Camera")


class HeadStateTally(Base):
    """What one camera saw of workers' heads in one hour, in three separate counts.

    The third count is the point of the table. On a head covered by a cap, a cloth cap or a
    hijab the checkpoint often emits a ``Hardhat`` box, so "helmet" and "not helmet" were
    never the only two answers the system could honestly give. ``uncertain`` is stored in its
    own column and no reader may add it to ``helmet``: ``app/core/head_state.py`` owns that
    arithmetic so the dashboard, the shift report and the export cannot each decide it
    differently.

    One row per camera per hour, written at most once a minute per camera, because the count
    exists to tell a supervisor where to look and not to record every frame the model saw.
    The row carries no picture of its own: a frame written outside the violation path is one
    the retention sweep does not know about, and an evidence file nobody expires is a leak
    dressed as evidence. A supervisor who wants to see the head opens that camera's live view.
    """

    __tablename__ = "head_state_tallies"
    __table_args__ = (
        UniqueConstraint("camera_id", "bucket_start", name="uq_head_state_tally_bucket"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    camera_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # The hour the samples fall in, UTC, truncated to the hour.
    bucket_start: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    # Heads the checkpoint supported as helmeted, heads with explicit negative evidence, and
    # heads it could not read either way. Sums, never a unique worker count.
    helmet: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    no_helmet: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    uncertain: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    camera: Mapped[Camera] = relationship("Camera")


class AlertSuppression(Base):
    """Alerts the repeat rules held back, counted per camera, rule, reason and minute.

    A cooldown or a rearm window is a decision not to tell anyone, and until now nothing
    recorded it: a supervisor looking at a quiet night could not tell "nothing happened" from
    "we decided not to tell you". A suppressed alert is not a delivered one and is never
    counted as one; this table is the separate, honest count.
    """

    __tablename__ = "alert_suppressions"
    __table_args__ = (
        UniqueConstraint(
            "camera_id",
            "rule",
            "reason",
            "bucket",
            name="uq_alert_suppressions_camera_rule_reason_bucket",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    camera_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # The violation this held-back alert belongs to: the newest row written for the same
    # camera and rule, which is the incident a repeat is a repeat of. NULL when no violation
    # row was written for that camera and rule in this process (a suppression can precede any
    # stored violation, and inventing a link is worse than a null one). Rows written before
    # this column existed keep NULL: a backfill would have to guess.
    violation_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("violations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    # The PPE rule the alert was for, in the product's own vocabulary: helmet, vest, gloves...
    rule: Mapped[str] = mapped_column(String(50), nullable=False)
    # Why it was held back: "cooldown" or "rearm".
    reason: Mapped[str] = mapped_column(String(20), nullable=False)
    bucket: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    suppressed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    camera: Mapped[Camera] = relationship("Camera")


class ServiceAccountToken(Base):
    """A token for an account that is not a person.

    A service account has no password and cannot sign in; it holds tokens, each with the
    capabilities it was issued for, an expiry and a revocation date. The value itself is never
    stored: only its hash, so a database copy cannot be replayed against the API.
    """

    __tablename__ = "service_account_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    # The capabilities this token may use, as a JSON list. Empty means none.
    capabilities: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DetectionRule(Base):
    """A rule that decides what counts as a violation, and whether it is live yet.

    Separation of duties is the point: the safety manager proposes, the site administrator
    approves, and a proposed rule changes nothing about detection until it is approved.
    """

    __tablename__ = "detection_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sites.id", ondelete="CASCADE"), nullable=False, index=True
    )
    zone: Mapped[str | None] = mapped_column(String(80), nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # What the rule does, as JSON: classes, thresholds, hours. Kept opaque here so the rule
    # engine can grow without a migration per option.
    definition: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="proposed", nullable=False)
    proposed_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    proposed_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    approved_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rejected_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    __table_args__ = (
        CheckConstraint(
            "status IN ('proposed', 'approved', 'rejected')",
            name="ck_detection_rules_status",
        ),
    )


class ApprovalRequest(Base):
    """Two people for one action.

    The request records what would happen and who asked. It does nothing until a different
    account with the approval capability accepts it, and it expires so a forgotten request
    cannot be approved weeks later against a changed world.
    """

    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    site_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    requested_by: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    decided_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired')",
            name="ck_approval_requests_status",
        ),
    )


class RetentionSetting(Base):
    """How long evidence is kept, per site, with the installation default when no row exists.

    The default is three years and evidence is sealed for seven: the record cannot be deleted
    or shortened by one person, which is why changing it goes through the approval table.
    """

    __tablename__ = "retention_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("sites.id", ondelete="CASCADE"), nullable=True, unique=True
    )
    evidence_days: Mapped[int] = mapped_column(Integer, default=1095, nullable=False)
    violations_days: Mapped[int] = mapped_column(Integer, default=1095, nullable=False)
    evidence_locked_days: Mapped[int] = mapped_column(Integer, default=2555, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, onupdate=utc_now, nullable=False
    )
    updated_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The approval this setting was applied under. The sweep acts only on a row that carries
    # one: a setting nobody approved is a wish, and a sweep must never delete a client's
    # evidence because of a wish.
    approval_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approved_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
