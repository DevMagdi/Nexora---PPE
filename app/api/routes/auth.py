from __future__ import annotations

import hashlib
import json
import secrets
import uuid
import asyncio
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbId
from app.core import totp
from app.core.auth import (
    SETUP_SESSION_KIND,
    SETUP_TOKEN_EXPIRE_MINUTES,
    access_cookie_name,
    clear_session_cookies,
    clear_setup_cookie,
    create_access_token,
    decode_token_payload,
    get_authenticated_user,
    get_current_user,
    get_setup_user,
    hash_password,
    require_capability,
    require_roles,
    set_media_cookie,
    set_session_cookies,
    set_setup_cookie,
    setup_cookie_name,
    verify_password,
)
from app.core.config import settings
from app.core.logging import get_logger
from app.core.password_policy import generate_password, validate_password
from app.core.rate_limit import get_client_ip
from app.core.roles import (
    CLI_ONLY_ROLES,
    PLATFORM_ADMIN,
    ROLE_LABELS,
    ROLE_LEVELS,
    ROLES,
    SERVICE_ACCOUNT,
    capabilities,
    may_hand_out,
    normalise_role,
    requires_2fa,
    requires_expiry,
    requires_portfolio,
    requires_site,
)
from app.db.audit import (
    add_audit_event,
    hash_identifier,
    record_read_event,
    verify_audit_trail,
)
from app.db.models import AuditLog, ServiceAccountToken, Site, User, UserSession, utc_now
from app.db.secret_box import CredentialError, decrypt_text, encrypt_text
from app.db.session import get_db
from app.schemas.auth import (
    AuditChainVerdictResponse,
    AuditCheckpointResponse,
    AuditLogResponse,
    LoginResponse,
    MeResponse,
    PasswordChangeRequest,
    RoleOption,
    RolesResponse,
    ServiceTokenIssuedResponse,
    ServiceTokenIssueRequest,
    SessionResponse,
    TotpEnrolRequest,
    UserCreateRequest,
    UserIssuedResponse,
    UserResponse,
    UserUpdateRequest,
)

router = APIRouter(prefix="/auth", tags=["auth"])
logger = get_logger(__name__)
DUMMY_PASSWORD_HASH = hash_password("Nexora dummy password not used for an account 2026!")


def _now():
    return utc_now()


async def _validate_site(db: AsyncSession, site_id: int | None) -> None:
    if site_id is not None and await db.get(Site, site_id) is None:
        raise HTTPException(status_code=404, detail="Site not found")


def _user_response(user: User) -> UserResponse:
    from app.core.roles import ROLE_LABELS
    from app.core.roles import level as role_level

    published = normalise_role(user.role) or user.role
    return UserResponse(
        id=user.id,
        username=user.username,
        # A row restored from an old dump can still carry a legacy name; the response model
        # publishes the catalogue, so it is resolved on the way out.
        role=published,
        # The same table the catalogue serves, so a screen can announce a role change without
        # keeping its own Arabic for it.
        role_label_ar=ROLE_LABELS.get(published, ""),
        level=role_level(user.role),
        zone=user.zone,
        portfolio=user.portfolio,
        access_expires_at=user.access_expires_at,
        site_id=user.site_id,
        is_active=user.is_active,
        must_change_password=user.must_change_password,
        created_at=user.created_at,
    )


def _require_site_for_role(role: str | None, site_id: int | None) -> None:
    """A site role without a site would see every plant, which is the opposite of the point."""
    if role and requires_site(role) and site_id is None:
        # Named after the role that was asked for: this said "contractor" for every site role,
        # including a viewer or a service account.
        from app.core.roles import ROLE_LABELS, normalise_role

        label = ROLE_LABELS.get(normalise_role(role) or role, role)
        raise HTTPException(
            status_code=422,
            detail=f"A {label} account must be confined to one site",
        )


def _require_portfolio_for_role(role: str | None, portfolio: str | None) -> None:
    """A portfolio owner without a portfolio used to read every site on the installation."""
    from app.core.roles import requires_portfolio

    if role and requires_portfolio(role) and not (portfolio or "").strip():
        raise HTTPException(
            status_code=422,
            detail="A portfolio owner must be assigned a portfolio",
        )


async def _require_zone_exists(db, site_id: int | None, zone: str | None) -> None:
    """The zone has to be a zone that exists, not a string that is not blank.

    A non-blank check passes a name one letter away from the real one, and the account then sees
    nothing while every rule reports it as correctly scoped - the same silent empty screen the
    zone-requiring rule was written to end. The names come from the zones actually drawn on the
    site's cameras, which is what the queries match against and what the seed already validates.
    """
    from app.db.models import Camera, CameraZone

    wanted = (zone or "").strip()
    if not wanted:
        return
    query = select(CameraZone.name).join(Camera, Camera.id == CameraZone.camera_id)
    if site_id is not None:
        query = query.where(Camera.site_id == site_id)
    known = sorted({row[0] for row in (await db.execute(query.distinct())).all()})
    if wanted in known:
        return
    if not known:
        raise HTTPException(
            status_code=422,
            detail=(
                "No zone is drawn on this site's cameras yet; draw one before assigning a "
                "zone-confined account"
            ),
        )
    raise HTTPException(
        status_code=422,
        detail=f"Unknown zone {wanted!r}; this site's cameras carry: {', '.join(known)}",
    )


def _require_zone_for_role(role: str | None, zone: str | None) -> None:
    """A zone-requiring role without a zone is a misconfiguration, not an empty queue.

    Fail-closed visibility is right and stays: a zone-requiring account with no zone sees
    nothing, because a query that leaked the whole site when the zone was blank is the bug that
    rule exists to prevent. What was wrong is that it happened silently - the account signed in,
    the queue was empty, and "nothing to do" is what the screen said. An account that can never
    see anything must not be creatable, and an existing one is reported as the configuration
    error it is.
    """
    from app.core.roles import requires_zone

    if role and requires_zone(role) and not (zone or "").strip():
        raise HTTPException(
            status_code=422,
            detail="A zone-confined role must be assigned a zone",
        )


def _generate_user_password(username: str) -> str:
    for _ in range(10):
        password = generate_password()
        try:
            validate_password(password, username)
            return password
        except ValueError:
            continue
    raise RuntimeError("Unable to generate a valid initial password")


async def _audit(
    db: AsyncSession,
    request: Request,
    action: str,
    *,
    actor_user_id: int | None = None,
    target_type: str | None = None,
    target_id: str | int | None = None,
    details: dict | None = None,
) -> None:
    await add_audit_event(
        db,
        action,
        actor_user_id=actor_user_id,
        target_type=target_type,
        target_id=target_id,
        ip_hash=hash_identifier(get_client_ip(request)),
        details=details,
    )


def _log_failed_login(username_hash: str, ip_hash: str, reason: str) -> None:
    # Never log usernames, passwords, cookies, or complete camera URIs.
    logger.warning(
        "Authentication rejected ip_hash=%s username_hash=%s reason=%s",
        ip_hash,
        username_hash,
        reason,
    )


async def _open_session(db: AsyncSession, request: Request, user: User) -> UserSession:
    """Record the device this login comes from, so it can be listed and cut on its own."""
    session = UserSession(
        id=str(uuid.uuid4()),
        user_id=user.id,
        ip_hash=hash_identifier(get_client_ip(request)),
        user_agent=(request.headers.get("user-agent") or "").strip()[:200] or None,
    )
    db.add(session)
    await db.flush()
    return session


def _session_id_from_request(request: Request) -> str | None:
    token = request.cookies.get(access_cookie_name(), "")
    if not token:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else ""
    if not token:
        return None
    try:
        return decode_token_payload(token).get("sid")
    except HTTPException:
        return None


def _setup_session_id(request: Request) -> str | None:
    """The setup session behind the enrolment cookie, if the request carries one."""
    token = request.cookies.get(setup_cookie_name(), "")
    if not token:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else ""
    if not token:
        return None
    try:
        return decode_token_payload(token, expected_type="totp_setup").get("sid")
    except HTTPException:
        return None


def _totp_secret_of(user: User) -> str | None:
    if not user.totp_secret_enc:
        return None
    try:
        return decrypt_text(user.totp_secret_enc)
    except CredentialError:
        # A seed that cannot be decrypted (key rotated or lost) is not a reason to let the
        # account in: it has to enrol again.
        return None


@router.post("/login", response_model=LoginResponse)
async def login(
    request: Request,
    response: Response,
    form: OAuth2PasswordRequestForm = Depends(),
    totp_code: str | None = Form(default=None),
    db: AsyncSession = Depends(get_db),
):
    client_ip = get_client_ip(request)
    ip_hash = hash_identifier(client_ip)
    rate_limiter = request.app.state.login_rate_limiter
    retry_after = await rate_limiter.check(client_ip)
    username = form.username.strip().casefold()[:100]
    username_hash = hash_identifier(username)

    if retry_after is not None:
        # A request rejected by the limiter is not written to the audit table;
        # otherwise a flood of already-blocked attempts could exhaust DB storage.
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Try again shortly.",
            headers={"Retry-After": str(retry_after)},
        )

    result = await db.execute(
        select(User).where(func.lower(User.username) == username).with_for_update()
    )
    user = result.scalar_one_or_none()
    now = _now()

    if user and user.locked_until and user.locked_until > now:
        # Keep locked-account and unknown-account failures externally indistinguishable.
        verify_password("invalid", DUMMY_PASSWORD_HASH)
        await _audit(
            db,
            request,
            "auth.login_failed",
            actor_user_id=user.id,
            target_type="user",
            target_id=user.id,
            details={"reason": "locked"},
        )
        await db.commit()
        _log_failed_login(username_hash, ip_hash, "locked")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
        )

    password_is_valid = False
    if len(form.password) <= 128:
        password_is_valid = verify_password(
            form.password,
            user.password_hash if user else DUMMY_PASSWORD_HASH,
        )
    else:
        verify_password("invalid", DUMMY_PASSWORD_HASH)

    if user is not None and user.is_active and password_is_valid:
        from app.core.roles import SERVICE_ACCOUNT, normalise_role

        if user.access_expires_at is not None and user.access_expires_at <= now:
            # The end date is a property of the account, not of a request: refusing here is
            # what stops a contractor whose site access ended from receiving a session that
            # every later request then answers 401 to. The message names the real reason.
            await _audit(
                db,
                request,
                "auth.login_failed",
                actor_user_id=user.id,
                target_type="user",
                target_id=user.id,
                details={"reason": "expired"},
            )
            await db.commit()
            _log_failed_login(username_hash, ip_hash, "expired")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="This account has expired",
            )

        if normalise_role(user.role) == SERVICE_ACCOUNT:
            # A service account is a token, not a person. It has no password to sign in with
            # and nothing to enrol, so the login is refused before anything is issued.
            await _audit(
                db,
                request,
                "auth.login_failed",
                actor_user_id=user.id,
                target_type="user",
                target_id=user.id,
                details={"reason": "service_account"},
            )
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Service accounts authenticate with a token, not a login",
            )

    if user is None or not user.is_active or not password_is_valid:
        if user is not None:
            recent_failure = (
                user.last_failed_login_at is not None
                and now - user.last_failed_login_at
                <= timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
            )
            user.failed_login_attempts = user.failed_login_attempts + 1 if recent_failure else 1
            user.last_failed_login_at = now
            if user.failed_login_attempts >= settings.LOGIN_LOCKOUT_ATTEMPTS:
                user.locked_until = now + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
                user.failed_login_attempts = 0
        await _audit(
            db,
            request,
            "auth.login_failed",
            actor_user_id=user.id if user else None,
            target_type="user" if user else None,
            target_id=user.id if user else None,
            details={"username_hash": username_hash, "reason": "invalid_credentials"},
        )
        await db.commit()
        _log_failed_login(username_hash, ip_hash, "invalid_credentials")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
        )

    # The second factor, before any cookie is issued. An account that must present one and
    # has not enrolled yet gets a setup token that can reach the enrolment endpoint only.
    if requires_2fa(user.role):
        secret = _totp_secret_of(user)
        if not user.totp_confirmed_at or not secret:
            secret = totp.generate_secret()
            user.totp_secret_enc = encrypt_text(secret)
            user.totp_confirmed_at = None
            user.totp_last_counter = None
            user.failed_login_attempts = 0
            user.last_failed_login_at = None
            user.locked_until = None
            await _audit(
                db,
                request,
                "auth.totp_setup_started",
                actor_user_id=user.id,
                target_type="user",
                target_id=user.id,
            )
            setup_session = UserSession(
                id=str(uuid.uuid4()),
                user_id=user.id,
                kind=SETUP_SESSION_KIND,
                expires_at=utc_now() + timedelta(minutes=SETUP_TOKEN_EXPIRE_MINUTES),
                ip_hash=hash_identifier(get_client_ip(request)),
                user_agent=(request.headers.get("user-agent") or "").strip()[:200] or None,
            )
            db.add(setup_session)
            await db.commit()
            set_setup_cookie(
                response,
                create_access_token(
                    str(user.id),
                    token_type="totp_setup",
                    token_version=user.token_version,
                    session_id=setup_session.id,
                ),
            )
            return LoginResponse(
                authenticated=False,
                must_change_password=user.must_change_password,
                totp_setup_required=True,
                totp_secret=secret,
                totp_provisioning_uri=totp.provisioning_uri(secret, user.username),
            )

        matched = totp.verify(secret, totp_code or "", last_counter=user.totp_last_counter)
        if matched is None:
            # A wrong or missing code counts against the same lockout as a wrong password:
            # otherwise the six digits could be brute-forced at full speed.
            recent_failure = (
                user.last_failed_login_at is not None
                and now - user.last_failed_login_at
                <= timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
            )
            user.failed_login_attempts = user.failed_login_attempts + 1 if recent_failure else 1
            user.last_failed_login_at = now
            if user.failed_login_attempts >= settings.LOGIN_LOCKOUT_ATTEMPTS:
                user.locked_until = now + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
                user.failed_login_attempts = 0
            await _audit(
                db,
                request,
                "auth.login_failed",
                actor_user_id=user.id,
                target_type="user",
                target_id=user.id,
                details={"reason": "totp_invalid"},
            )
            await db.commit()
            _log_failed_login(username_hash, ip_hash, "totp_invalid")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect authentication code",
            )
        user.totp_last_counter = matched

    user.failed_login_attempts = 0
    user.last_failed_login_at = None
    user.locked_until = None
    session = await _open_session(db, request, user)
    await _audit(
        db,
        request,
        "auth.login_succeeded",
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"session_id": session.id, "second_factor": requires_2fa(user.role)},
    )
    await db.commit()
    set_session_cookies(response, user, session.id)
    return LoginResponse(must_change_password=user.must_change_password)


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_authenticated_user),
):
    # Only this device is signed out: the point of a session list is that the laptop at home
    # keeps working when the tablet on site signs out.
    session_id = _session_id_from_request(request)
    if session_id:
        session = await db.get(UserSession, session_id)
        if session is not None and session.user_id == user.id and session.revoked_at is None:
            session.revoked_at = utc_now()
            session.revoked_reason = "logout"
    await _audit(
        db,
        request,
        "auth.logout",
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"session_id": session_id},
    )
    await db.commit()
    clear_session_cookies(response)


@router.post("/media-token", status_code=204)
async def renew_media_token(
    request: Request,
    response: Response,
    user: User = Depends(get_authenticated_user),
):
    if user.must_change_password:
        raise HTTPException(status_code=403, detail="Password change required")
    set_media_cookie(response, user, _session_id_from_request(request))


@router.post("/totp/enrol", response_model=LoginResponse)
async def enrol_totp(
    body: TotpEnrolRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_setup_user),
):
    """Confirm the authenticator and open the first real session for this account.

    Reached only with a setup token, which a correct password alone issues and which expires
    in ten minutes. Nothing else in the product accepts it.
    """
    if user.totp_confirmed_at is not None:
        raise HTTPException(status_code=409, detail="Two-factor authentication is already set up")
    secret = _totp_secret_of(user)
    if not secret:
        raise HTTPException(status_code=409, detail="Start the login again to get a new secret")
    matched = totp.verify(secret, body.code)
    if matched is None:
        await _audit(
            db,
            request,
            "auth.totp_enrol_failed",
            actor_user_id=user.id,
            target_type="user",
            target_id=user.id,
        )
        await db.commit()
        raise HTTPException(status_code=400, detail="The code does not match")

    user.totp_confirmed_at = utc_now()
    user.totp_last_counter = matched
    # The setup session is spent: the token that reached this route cannot be used again.
    setup_session_id = _setup_session_id(request)
    if setup_session_id:
        setup_session = await db.get(UserSession, setup_session_id)
        if setup_session is not None and setup_session.user_id == user.id:
            setup_session.revoked_at = utc_now()
            setup_session.revoked_reason = "enrolment_completed"
    session = await _open_session(db, request, user)
    await _audit(
        db,
        request,
        "auth.totp_enrolled",
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"session_id": session.id},
    )
    await db.commit()
    clear_setup_cookie(response)
    set_session_cookies(response, user, session.id)
    return LoginResponse(must_change_password=user.must_change_password)


@router.get("/sessions", response_model=list[SessionResponse])
async def list_sessions(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    current = _session_id_from_request(request)
    rows = (
        (
            await db.execute(
                select(UserSession)
                .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
                .order_by(UserSession.last_seen_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        SessionResponse(
            id=row.id,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            user_agent=row.user_agent,
            current=row.id == current,
        )
        for row in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(
    session_id: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Cut one device. Someone else's session answers 404, the same as one that is not there."""
    session = await db.get(UserSession, session_id)
    if session is None or session.user_id != user.id:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.revoked_at is None:
        session.revoked_at = utc_now()
        session.revoked_reason = "revoked_by_user"
        await _audit(
            db,
            request,
            "auth.session_revoked",
            actor_user_id=user.id,
            target_type="user",
            target_id=user.id,
            details={"session_id": session.id},
        )
        await db.commit()
    if session_id == _session_id_from_request(request):
        clear_session_cookies(response)


@router.get("/me", response_model=MeResponse)
async def me(user: User = Depends(get_current_user)):
    return MeResponse(
        id=user.id,
        username=user.username,
        role=user.role,
        must_change_password=user.must_change_password,
        capabilities=capabilities(user.role),
        site_id=user.site_id,
    )


@router.post("/change-password", response_model=LoginResponse)
async def change_password(
    body: PasswordChangeRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_authenticated_user),
):
    if not verify_password(body.current_password, user.password_hash):
        await _audit(
            db,
            request,
            "auth.password_change_failed",
            actor_user_id=user.id,
            target_type="user",
            target_id=user.id,
            details={"reason": "current_password_mismatch"},
        )
        await db.commit()
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    try:
        validate_password(body.new_password, user.username)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if verify_password(body.new_password, user.password_hash):
        raise HTTPException(
            status_code=422, detail="New password must be different from the current password"
        )

    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.token_version += 1
    user.failed_login_attempts = 0
    user.last_failed_login_at = None
    user.locked_until = None
    await _audit(
        db,
        request,
        "auth.password_changed",
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    # The device that changed the password keeps working, on a session of its own: the old
    # session row is not reused, because its tokens are dead the moment the version moved.
    session = await _open_session(db, request, user)
    await _audit(
        db,
        request,
        "auth.session_opened",
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"session_id": session.id, "reason": "password_changed"},
    )
    await db.commit()
    await db.refresh(user)
    set_session_cookies(response, user, session.id)
    return LoginResponse(must_change_password=False)


def role_catalogue(actor: User | None = None) -> RolesResponse:
    """The catalogue payload, built in one place.

    The route serves it, and the export the frontend suite is checked against is generated from
    it, so the console's copy of the roles is compared with the server's own answer rather than
    with a second list someone typed.

    With an actor, ``assignable`` answers the question the create form is really asking: may
    this account hand that role out? The rule is :func:`app.core.roles.may_assign` and nowhere
    else, so a screen that lists only the assignable roles cannot offer a role the API would
    refuse, and cannot drift from the API either. Seniority alone would not be enough: a
    contractor administrator may hand out only the contractor roles, which no level ordering
    says.
    """
    return RolesResponse(
        roles=[
            RoleOption(
                key=role,
                label_ar=ROLE_LABELS[role],
                # The rule, not a list: `may_hand_out` refuses the CLI-only roles and asks
                # `may_assign` for the rest, so a screen is never offered a role the API would
                # refuse. A platform administrator and a service account are both CLI-only -
                # see `CLI_ONLY_ROLES` for why - and a role added there disappears from here.
                assignable=may_hand_out(actor.role if actor is not None else None, role),
                level=ROLE_LEVELS[role],
                requires_portfolio=requires_portfolio(role),
            )
            for role in ROLES
        ]
    )


@router.get("/roles", response_model=RolesResponse)
async def list_roles(user: User = Depends(require_roles(*ROLES))):
    """The roles this installation has, named once, by the server.

    The users screen carried its own list of two roles and its own Arabic for them, so it
    disagreed with the server about what exists and what a supervisor is called. A catalogue is
    the single source: the screen stops keeping a second opinion.

    The catalogue is the same for every reader; what differs is which roles it says this reader
    may hand out, because that is the question the create form asks of it.
    """
    return role_catalogue(user)


@router.get("/users", response_model=list[UserResponse])
async def list_users(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_capability("manage_users")),
):
    """The accounts this administrator administers, and no others.

    The list used to answer with every account on the installation, so an administrator confined
    to one plant read another plant's staff - the one screen that names people, on the one query
    that ignored the site boundary. Nexora is sold per plant, and some customers run several.

    Two rules, each taken from the place that already owns it. The site boundary is
    `apply_site_scope` from `app.api.deps`, the same rule cameras, sites and violations are
    confined by and the same one `_refuse_foreign_site` applies to a single row on the write
    paths. Where the catalogue says which roles this administrator may hand out
    (`ASSIGNABLE_ROLES`), the list is limited to those roles plus the actor's own account: a
    contractor's administrator is confined to a site but answers for its contractors only, and
    without that second rule it read the client's site administrator and safety staff at the
    plant it works in - every one of which the API refuses to change. The account has no firm
    on it, so that rule is role and site, not firm: a peer contractor's own workers at the same
    plant are in the list.

    What it does not promise: a peer at the actor's own level is still listed where the
    catalogue has no assignable set to narrow it (a site administrator, whose list stays every
    account at its site). The level rule is a write rule that refuses that peer with 403, not a
    reason to hide a row the screen has to render.
    """
    from app.api.deps import apply_site_scope
    from app.core.roles import ASSIGNABLE_ROLES, normalise_role

    query = apply_site_scope(select(User), admin, User.site_id)
    assignable = ASSIGNABLE_ROLES.get(normalise_role(admin.role))
    if assignable:
        query = query.where(or_(User.role.in_(assignable), User.id == admin.id))
    result = await db.execute(query.order_by(User.id))
    return [_user_response(user) for user in result.scalars().all()]


def _refuse_cli_only_role(actor_role: str, role: str) -> None:
    """A CLI-only role is provisioned from the command line, and the refusal says so.

    The level rule refuses these too, and its message named the level: an operator creating a
    service account read "cannot create or change an account at level 5 or above", concluded the
    level was the obstacle, and went looking for one that works. No screen can create this
    account at any level - a service account cannot sign in, so a password issued here is a
    login nobody can use - so the refusal names the command that does provision it.
    """
    from app.core.roles import outranks

    target = normalise_role(role)
    # A service account is CLI-only for everyone: no level makes a screen the right place. A
    # platform administrator is CLI-only for an actor who outranks it, but an actor who does
    # not is stopped by the level rule, and telling them to run the CLI command would suggest
    # the action is theirs if only they used the right tool.
    if target in CLI_ONLY_ROLES and (
        target == SERVICE_ACCOUNT or outranks(normalise_role(actor_role), target)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"A {target} account is provisioned from the command line, not from this "
                "screen: python -m app.cli create-user --username <username> "
                f"--role {target}"
            ),
        )


def _refuse_unless_outranks(actor: User, target_role: str) -> None:
    """Rule 2: an administrator may not create or promote an account at or above itself.

    Without this a site administrator can mint a platform administrator, which makes every
    other boundary in the product decorative.
    """
    from app.core.roles import level, may_assign

    if not may_assign(actor.role, target_role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"A {normalise_role(actor.role) or actor.role} account cannot create or change "
                f"an account at level {level(target_role)} or above"
            ),
        )


def _refuse_foreign_site(actor: User, site_id: int | None) -> None:
    """An account confined to one site administers that site and no other.

    Without this a site administrator created an account in another plant, was handed its
    initial password in the response, and could sign in as it: one site's administrator reading
    another site's record. The site is the tenant boundary in this product, so it holds on the
    administrative paths too.

    The comparison is not written here: `in_site_scope` is the object-level half of the rule
    `list_users` applies as a query filter, so a read and a write cannot disagree about where
    the boundary is.
    """
    from app.api.deps import in_site_scope

    if not in_site_scope(actor, site_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An account confined to a site administers that site only",
        )


@router.post("/users", response_model=UserIssuedResponse, status_code=201)
async def create_user(
    body: UserCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_capability("manage_users")),
):
    username = body.username.strip().casefold()
    existing = await db.execute(select(User.id).where(func.lower(User.username) == username))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Username already exists")

    _refuse_cli_only_role(admin.role, body.role)
    _refuse_unless_outranks(admin, body.role)
    await _validate_site(db, body.site_id)
    _refuse_foreign_site(admin, body.site_id)
    _require_site_for_role(body.role, body.site_id)
    _require_portfolio_for_role(body.role, body.portfolio)
    _require_zone_for_role(body.role, body.zone)
    if requires_expiry(body.role) and body.access_expires_at is None:
        # A contractor without an end date is an account nobody will remember to switch off.
        raise HTTPException(
            status_code=422,
            detail="A contractor account must carry an access end date",
        )
    await _require_zone_exists(db, body.site_id, body.zone)
    password = _generate_user_password(username)
    user = User(
        username=username,
        password_hash=hash_password(password),
        role=body.role,
        site_id=body.site_id,
        zone=body.zone,
        portfolio=body.portfolio,
        access_expires_at=body.access_expires_at,
        is_active=True,
        must_change_password=True,
    )
    db.add(user)
    await db.flush()
    await _audit(
        db,
        request,
        "user.created",
        actor_user_id=admin.id,
        target_type="user",
        target_id=user.id,
        details={"role": user.role, "site_id": user.site_id},
    )
    await db.commit()
    await db.refresh(user)
    issued = _user_response(user).model_dump()
    return UserIssuedResponse(**issued, initial_password=password)


@router.patch("/users/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: DbId,
    body: UserUpdateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_capability("manage_users")),
):
    user = await db.get(User, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    from app.core.roles import level

    # Rule 2 applies to editing too: an account at or above the actor's level is out of reach,
    # and a role change must land strictly below it.
    _refuse_foreign_site(admin, user.site_id)
    if level(user.role) >= level(admin.role) and user.id != admin.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="That account is at or above your level",
        )
    if body.role is not None and body.role != user.role:
        _refuse_cli_only_role(admin.role, body.role)
        _refuse_unless_outranks(admin, body.role)

    if user.id == admin.id and (
        body.is_active is False
        or normalise_role(body.role or user.role) != normalise_role(user.role)
    ):
        # Forbidden, not a bad request: the request is well formed and the policy refuses it.
        # 400 told a client its input was wrong when the input was fine.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot deactivate or demote your own admin account",
        )

    # The stored role is the catalogue's name; "admin" is only a legacy alias that
    # normalises to it. Comparing the raw column meant this guard never fired on a real
    # account, so an administrator could demote itself and the last-admin check never ran.
    was_admin = normalise_role(user.role) == PLATFORM_ADMIN
    changes: list[str] = []
    if body.role is not None and body.role != user.role:
        user.role = body.role
        changes.append("role")
    if body.is_active is not None and body.is_active != user.is_active:
        user.is_active = body.is_active
        changes.append("is_active")
    if "zone" in body.model_fields_set and body.zone != user.zone:
        user.zone = body.zone
        changes.append("zone")
    if "portfolio" in body.model_fields_set and body.portfolio != user.portfolio:
        user.portfolio = body.portfolio
        changes.append("portfolio")
    if "site_id" in body.model_fields_set and body.site_id != user.site_id:
        await _validate_site(db, body.site_id)
        _refuse_foreign_site(admin, body.site_id)
        user.site_id = body.site_id
        changes.append("site_id")
    # The rule applies to the account's final shape, not to one field of one request: an
    # account promoted to contractor while it still spans every site is not a contractor.
    _require_site_for_role(user.role, user.site_id)
    _require_portfolio_for_role(user.role, user.portfolio)
    _require_zone_for_role(user.role, user.zone)
    await _require_zone_exists(db, user.site_id, user.zone)

    if was_admin and (normalise_role(user.role) != PLATFORM_ADMIN or not user.is_active):
        admins = await db.execute(
            select(func.count(User.id)).where(
                func.lower(User.role).in_(("platform_admin", "admin")),
                User.is_active.is_(True),
                User.id != user.id,
            )
        )
        if admins.scalar_one() < 1:
            raise HTTPException(
                status_code=409, detail="At least one active administrator must remain"
            )

    if changes:
        user.token_version += 1
        await _audit(
            db,
            request,
            "user.updated",
            actor_user_id=admin.id,
            target_type="user",
            target_id=user.id,
            details={"changed_fields": changes},
        )
        await db.commit()
        await db.refresh(user)
    return _user_response(user)


@router.post("/users/{user_id}/reset-password", response_model=UserIssuedResponse)
async def reset_user_password(
    user_id: DbId,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_roles("admin")),
):
    user = await db.get(User, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    password = _generate_user_password(user.username)
    user.password_hash = hash_password(password)
    user.must_change_password = True
    user.token_version += 1
    user.failed_login_attempts = 0
    user.last_failed_login_at = None
    user.locked_until = None
    await _audit(
        db,
        request,
        "user.password_reset",
        actor_user_id=admin.id,
        target_type="user",
        target_id=user.id,
    )
    await db.commit()
    await db.refresh(user)
    issued = _user_response(user).model_dump()
    return UserIssuedResponse(**issued, initial_password=password)


@router.get("/audit-log", response_model=list[AuditLogResponse])
async def get_audit_log(
    request: Request,
    response: Response,
    page: int = Query(1, ge=1, le=1_000_000),
    page_size: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    # The trail is read by the accounts the table gives view_audit: the platform operator, a
    # site's administrator, the HSE manager and the auditor.
    user: User = Depends(require_capability("view_audit")),
):
    query = select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    if user.site_id is not None:
        # A site-confined account reads its own site's trail. Installation-wide rows (a
        # platform login, an action recorded before the column existed) are not its record and
        # are not shown; the platform operator reads everything.
        #
        # The condition is on the value rather than on the role's scope kind, and that is safe
        # only because ``_enforce_capability`` in app/core/auth.py refuses a site-scoped role
        # with no site before this route runs. If that refusal is ever relaxed, this filter
        # becomes a role check that silently reads the whole installation.
        query = query.where(AuditLog.site_id == user.site_id)
    if user.site_id is not None:
        # Stated on the response, not left to the console to guess: rows written before the
        # site column existed are installation-wide and are not part of this view. A backfill
        # is impossible without breaking every seal, because the site is folded into the chain
        # hash on rows that carry it.
        response.headers["X-Audit-Scope"] = "site"
        response.headers["X-Audit-Note"] = (
            "rows written before the site column existed are installation-wide and are not "
            "shown to site-scoped readers"
        )
    else:
        response.headers["X-Audit-Scope"] = "installation"
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size))
    # Reading the record is itself a record: who looked at the audit trail is a question an
    # investigation asks, and the HSE officer now has access to it as well as the admin.
    await record_read_event(
        "audit.read",
        db,
        actor_user_id=user.id,
        target_type="audit_log",
        target_id=None,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"page": page, "page_size": page_size},
    )
    return [
        AuditLogResponse(
            id=event.id,
            actor_user_id=event.actor_user_id,
            action=event.action,
            target_type=event.target_type,
            target_id=event.target_id,
            ip_hash=event.ip_hash,
            details=event.details,
            created_at=event.created_at,
        )
        for event in result.scalars().all()
    ]


# The verifier walks the trail and hashes every row it reads, so the answer is computed at most
# once per window and reused while the trail has not grown. The newest row id is one indexed
# read, which is what makes the cache key cheap. The verdict route deliberately writes no audit
# row of its own: a row per check would change that key on every call, and the cache would never
# hit. Reading the trail is already recorded by the list route the same screen calls.
_VERDICT_TTL = timedelta(seconds=60)
# The floor between two walks, whatever the caller asks for. `?deep=true` exists so a retry is
# not answered by the same cached verdict; it is not a licence to walk 20,000 rows and hash each
# one per request, which would let one account spend the server's time in the request loop. A
# deep request inside the floor gets the last verdict, marked cached, and the next walk after it.
_WALK_MIN_INTERVAL = timedelta(seconds=10)
_verdict_cache: dict[str, object] = {
    "key": None,
    "verdict": None,
    "computed_at": None,
    "walked_at": None,
}
_verdict_lock = asyncio.Lock()


def _verdict_response(
    verdict: dict, computed_at: datetime, *, cached: bool
) -> AuditChainVerdictResponse:
    checkpoint = verdict.get("checkpoint")
    return AuditChainVerdictResponse(
        ok=verdict["ok"],
        code=verdict["code"],
        first_bad_id=verdict["first_bad_id"],
        reason=verdict["reason"],
        unsealed=verdict["unsealed"],
        sealed_checked=verdict["sealed_checked"],
        checkpoint=AuditCheckpointResponse(**checkpoint) if checkpoint else None,
        tail_anchored=verdict["tail_anchored"],
        rows_since_anchor=verdict["rows_since_anchor"],
        checked_rows=verdict["checked_rows"],
        total_rows=verdict["total_rows"],
        complete=verdict["complete"],
        computed_at=computed_at,
        cached=cached,
    )


@router.get("/audit-log/verify", response_model=AuditChainVerdictResponse)
async def verify_audit_log(
    deep: bool = Query(
        False,
        description=(
            "Recompute instead of reusing a verdict from the last minute. The default is the "
            "cached answer; the walk costs one hash per row it reads."
        ),
    ),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_capability("view_audit")),
):
    """The verifier's verdict on the trail's seals and on its anchor.

    The walk is bounded (see ``verify_audit_trail``): it reads at most the newest 20,000 rows,
    and when the trail is longer than that the answer says how many rows it read rather than
    reporting a bare "ok". At most one walk runs per 10 seconds per process, and ``?deep=true``
    asks for a fresh one rather than the cached verdict; inside that floor it is answered with
    the last verdict and ``cached: true``. The answer carries ``computed_at`` so a reused verdict
    is never read as one computed now.
    """
    newest_id = (await db.execute(select(func.max(AuditLog.id)))).scalar_one_or_none()
    key = str(newest_id)

    def cached_answer() -> AuditChainVerdictResponse | None:
        verdict = _verdict_cache["verdict"]
        computed_at = _verdict_cache["computed_at"]
        if not isinstance(verdict, dict) or not isinstance(computed_at, datetime):
            return None
        if _verdict_cache["key"] != key or utc_now() - computed_at >= _VERDICT_TTL:
            return None
        return _verdict_response(verdict, computed_at, cached=True)

    if not deep:
        answer = cached_answer()
        if answer is not None:
            return answer
    async with _verdict_lock:
        # Checked again under the lock: two screens opening together must not walk twice.
        if not deep:
            answer = cached_answer()
            if answer is not None:
                return answer
        walked_at = _verdict_cache["walked_at"]
        if isinstance(walked_at, datetime) and utc_now() - walked_at < _WALK_MIN_INTERVAL:
            # The floor applies to deep requests too: a walk that just ran is the freshest
            # answer there is, and the field says it was reused.
            verdict = _verdict_cache["verdict"]
            computed_at = _verdict_cache["computed_at"]
            if isinstance(verdict, dict) and isinstance(computed_at, datetime):
                return _verdict_response(verdict, computed_at, cached=True)
        moment = utc_now()
        verdict = await verify_audit_trail(db)
        _verdict_cache.update(
            key=key, verdict=verdict, computed_at=moment, walked_at=moment
        )
    logger.info(
        "audit.verify total_rows=%s checked_rows=%s complete=%s ok=%s deep=%s",
        verdict["total_rows"],
        verdict["checked_rows"],
        verdict["complete"],
        verdict["ok"],
        deep,
    )
    return _verdict_response(verdict, moment, cached=False)


@router.post("/service-tokens", response_model=ServiceTokenIssuedResponse, status_code=201)
async def issue_service_token(
    body: ServiceTokenIssueRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    # Only the platform operator holds this capability. A service token is an installation
    # identity, not a plant's; a site administrator minting one would be minting a credential
    # that outlives its own account.
    user: User = Depends(require_capability("manage_service_tokens")),
):
    """Mint a token for a service account, and show it once.

    The verification path already existed and nothing could create the row it verifies, so the
    published capability had no way to be used. The token is returned here and only its hash is
    stored; a copy of the database cannot be replayed against the API.
    """
    from app.core.roles import SERVICE_ACCOUNT, normalise_role

    username = body.username.strip().casefold()
    target = (
        await db.execute(select(User).where(func.lower(User.username) == username))
    ).scalar_one_or_none()
    if target is None or normalise_role(target.role) != SERVICE_ACCOUNT:
        raise HTTPException(status_code=404, detail="Service account not found")
    if not target.is_active:
        raise HTTPException(status_code=409, detail="Service account is disabled")

    issued = sorted(set(body.capabilities))
    from app.core.roles import capabilities as role_capabilities

    allowed = set(role_capabilities(target.role))
    unknown = sorted(set(issued) - allowed)
    if unknown:
        # Validated against the account's role, not only the global catalogue: a token must not
        # publish a capability the table says this account cannot hold.
        raise HTTPException(
            status_code=422,
            detail="This service account's role does not carry: " + ", ".join(unknown),
        )
    expires_at = body.expires_at
    if expires_at is not None and expires_at.tzinfo is not None:
        from datetime import UTC

        expires_at = expires_at.astimezone(UTC).replace(tzinfo=None)
    raw = secrets.token_urlsafe(32)
    row = ServiceAccountToken(
        user_id=target.id,
        label=body.label.strip(),
        token_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        capabilities=json.dumps(issued),
        created_by=user.id,
        expires_at=expires_at,
    )
    db.add(row)
    await db.flush()
    await _audit(
        db,
        request,
        "service_token.issued",
        actor_user_id=user.id,
        target_type="user",
        target_id=target.id,
        details={"label": row.label, "capabilities": issued},
    )
    await db.commit()
    return ServiceTokenIssuedResponse(
        id=row.id,
        username=target.username,
        label=row.label,
        capabilities=issued,
        expires_at=row.expires_at,
        token=raw,
    )
