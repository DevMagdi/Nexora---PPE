from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordBearer
from jwt.exceptions import PyJWTError
from passlib.context import CryptContext
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import jwt_secret_issues, settings
from app.db.availability import DatabaseNotAnswering
from app.db.models import User
from app.db.session import get_db

pwd_context = CryptContext(
    schemes=["pbkdf2_sha256"],
    deprecated="auto",
    pbkdf2_sha256__default_rounds=600_000,
)
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)

TokenType = Literal["access", "media", "totp_setup"]
# A session is touched at most once a minute: a write per request would be a write per frame
# on a busy site, and the session list only needs to answer "when was this last used".
LAST_SEEN_RESOLUTION = timedelta(seconds=60)


def ensure_jwt_secret_strength() -> None:
    """Fail closed when the configured JWT secret is too weak for HS256.

    Settings validation already rejects weak values at startup; this guard also
    covers a secret weakened at runtime (tests, embedding) and replaces PyJWT's
    cryptic InsecureKeyLengthWarning with an actionable error.
    """
    issues = jwt_secret_issues(settings.JWT_SECRET)
    if issues:
        raise RuntimeError(
            "JWT_SECRET is too weak for HS256: "
            + "; ".join(issues)
            + ". Set a strong JWT_SECRET (at least 32 random bytes) — generate one "
            "with `python scripts/gen_jwt_secret.py`. See docs/LOCAL_RUN_TROUBLESHOOTING_AR.md."
        )


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return pwd_context.verify(password, password_hash)
    except (ValueError, TypeError):
        return False


def create_access_token(
    sub: str,
    expires_minutes: int | None = None,
    *,
    token_type: TokenType = "access",
    token_version: int = 0,
    session_id: str | None = None,
) -> str:
    ensure_jwt_secret_strength()
    if expires_minutes is not None:
        minutes = expires_minutes
    elif token_type == "media":
        minutes = settings.MEDIA_TOKEN_EXPIRE_MINUTES
    elif token_type == "totp_setup":
        minutes = SETUP_TOKEN_EXPIRE_MINUTES
    else:
        minutes = settings.ACCESS_TOKEN_EXPIRE_MINUTES
    expires_at = datetime.now(UTC) + timedelta(minutes=minutes)
    payload = {
        "sub": sub,
        "exp": expires_at,
        "iat": datetime.now(UTC),
        "token_type": token_type,
        "ver": token_version,
    }
    if session_id:
        payload["sid"] = session_id
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


# A setup token only exists between a correct password and a confirmed authenticator: it can
# reach the enrolment endpoints and nothing else.
SETUP_TOKEN_EXPIRE_MINUTES = 10
# The kind of session a setup token belongs to. A session of this kind is accepted by the
# enrolment route alone, and an access or media token is never accepted there.
SETUP_SESSION_KIND = "totp_setup"
ACCESS_SESSION_KIND = "access"


def decode_token_payload(token: str, expected_type: TokenType = "access") -> dict:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token:
        raise credentials_exception
    ensure_jwt_secret_strength()
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
        if payload.get("token_type") != expected_type:
            raise credentials_exception
        if not payload.get("sub") or not payload.get("exp"):
            raise credentials_exception
        int(payload["sub"])
        if int(payload.get("ver", 0)) < 0:
            raise credentials_exception
        return payload
    except (PyJWTError, KeyError, TypeError, ValueError) as exc:
        raise credentials_exception from exc


def decode_token_user_id(token: str, expected_type: TokenType = "access") -> int:
    return int(decode_token_payload(token, expected_type)["sub"])


def access_cookie_name() -> str:
    name = settings.ACCESS_COOKIE_NAME
    return f"__Host-{name}" if settings.APP_ENV == "prod" else name


def media_cookie_name() -> str:
    name = settings.MEDIA_COOKIE_NAME
    return f"__Host-{name}" if settings.APP_ENV == "prod" else name


def _set_cookie(
    response: Response,
    *,
    name: str,
    value: str,
    max_age: int,
) -> None:
    response.set_cookie(
        key=name,
        value=value,
        max_age=max_age,
        httponly=True,
        secure=settings.APP_ENV in {"staging", "prod"},
        samesite="strict",
        path="/",
    )


def set_session_cookies(response: Response, user: User, session_id: str | None = None) -> None:
    access_token = create_access_token(
        str(user.id),
        settings.ACCESS_TOKEN_EXPIRE_MINUTES,
        token_type="access",
        token_version=user.token_version,
        session_id=session_id,
    )
    media_token = create_access_token(
        str(user.id),
        settings.MEDIA_TOKEN_EXPIRE_MINUTES,
        token_type="media",
        token_version=user.token_version,
        session_id=session_id,
    )
    _set_cookie(
        response,
        name=access_cookie_name(),
        value=access_token,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    _set_cookie(
        response,
        name=media_cookie_name(),
        value=media_token,
        max_age=settings.MEDIA_TOKEN_EXPIRE_MINUTES * 60,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


def set_media_cookie(response: Response, user: User, session_id: str | None = None) -> None:
    token = create_access_token(
        str(user.id),
        settings.MEDIA_TOKEN_EXPIRE_MINUTES,
        token_type="media",
        token_version=user.token_version,
        session_id=session_id,
    )
    _set_cookie(
        response,
        name=media_cookie_name(),
        value=token,
        max_age=settings.MEDIA_TOKEN_EXPIRE_MINUTES * 60,
    )
    response.headers["Cache-Control"] = "no-store"


def setup_cookie_name() -> str:
    return "totp_setup"


def set_setup_cookie(response: Response, token: str) -> None:
    _set_cookie(
        response,
        name=setup_cookie_name(),
        value=token,
        max_age=SETUP_TOKEN_EXPIRE_MINUTES * 60,
    )


def clear_setup_cookie(response: Response) -> None:
    response.delete_cookie(
        key=setup_cookie_name(),
        path="/",
        secure=settings.APP_ENV in {"staging", "prod"},
        httponly=True,
        samesite="strict",
    )


def clear_session_cookies(response: Response) -> None:
    secure = settings.APP_ENV in {"staging", "prod"}
    for name in (access_cookie_name(), media_cookie_name()):
        response.delete_cookie(
            key=name,
            path="/",
            secure=secure,
            httponly=True,
            samesite="strict",
        )
    response.headers["Cache-Control"] = "no-store"


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _load_user_from_token(
    token: str,
    *,
    expected_type: TokenType,
    db: AsyncSession,
) -> User:
    payload = decode_token_payload(token, expected_type)
    user = await db.get(User, int(payload["sub"]))
    if user is None or not user.is_active or user.token_version != int(payload.get("ver", 0)):
        raise _unauthorized()
    await _check_session(db, payload, user, expected_type=expected_type)
    return user


async def _check_session(
    db: AsyncSession, payload: dict, user: User, *, expected_type: TokenType
) -> None:
    """A token minted for a session dies with that session, and a setup session goes no further.

    Every token names a session, including the enrolment token, which names a short-lived
    session of its own kind. That kind is accepted by the enrolment route and by nothing else,
    so there is no token in the product that skips the session check.
    """
    from app.db.models import UserSession

    session_id = payload.get("sid")
    if not session_id:
        # A token with no session cannot be revoked, listed or attributed to a device.
        raise _unauthorized()
    session = await db.get(UserSession, str(session_id))
    if session is None or session.user_id != user.id or session.revoked_at is not None:
        raise _unauthorized()
    now = datetime.now(UTC).replace(tzinfo=None)
    if session.kind == SETUP_SESSION_KIND:
        # A setup session reaches the enrolment route and nowhere else, and only until it
        # expires or is consumed by a successful enrolment.
        if expected_type != "totp_setup":
            raise _unauthorized()
        if session.expires_at is not None and session.expires_at <= now:
            raise _unauthorized()
    elif expected_type == "totp_setup":
        raise _unauthorized()
    if session.last_seen_at is None or now - session.last_seen_at >= LAST_SEEN_RESOLUTION:
        session.last_seen_at = now


PROBE_TIMEOUT_SECONDS = 2.0


def _pool_has_no_free_connection(db: AsyncSession) -> bool:
    """Whether this session's pool really has nothing to hand out.

    The one fact that separates a busy pool from a cold first connection. Both stall, and only
    one of them is saturation, so the answer decides which word the client is given.
    """
    try:
        pool = db.bind.pool
        # Nothing idle, and at least a full pool's worth checked out: that is a pool with
        # nothing to hand out. Comparing checked-out against size plus overflow instead
        # answers "are there at most max_overflow idle connections", which is not the fact.
        return pool.checkedin() == 0 and pool.checkedout() >= pool.size()
    except Exception:  # noqa: BLE001 - an unknown pool is not evidence of saturation
        return False


async def _database_failure(db: AsyncSession) -> BaseException | None:
    """The database's own failure if it cannot answer a trivial query, or None if it can.

    Called only where authentication is about to answer 401. A 401 says the credential was
    judged and found bad; a request that never reached the database judged nothing, and the
    difference matters during an outage, when every user is told their session expired and
    goes off to reset a password that was never the problem. One extra round trip on the
    failure path is cheap; a plant full of supervisors locked out of a working site is not.

    Both steps are bounded, and they are separate because they mean different things: no
    connection in time is a busy pool, no answer in time is a database that is not answering.
    Neither is a claim that the database is down when the process only knows it was slow, and
    both are answered as 503 by the outage handler - which is why a timeout is returned as a
    database exception here: an asyncio timeout carries asyncio frames and no database frame,
    so the classifier would not recognise it and it would escape as a 500.
    """
    import sqlalchemy.exc as sqlalchemy_errors

    try:
        async with asyncio.timeout(PROBE_TIMEOUT_SECONDS):
            await db.connection()
    except TimeoutError:
        if _pool_has_no_free_connection(db):
            return sqlalchemy_errors.TimeoutError(
                "authentication probe could not acquire a connection", None, Exception()
            )
        return DatabaseNotAnswering("authentication probe could not acquire a connection in time")
    try:
        async with asyncio.timeout(PROBE_TIMEOUT_SECONDS):
            await db.execute(text("SELECT 1"))
    except TimeoutError:
        return DatabaseNotAnswering("authentication probe did not get an answer in time")
    except Exception as exc:  # noqa: BLE001 - classified by the outage handler, not here
        return exc
    return None


async def get_authenticated_user(
    request: Request,
    bearer_token: str | None = Depends(oauth2_scheme_optional),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Authenticate a browser session cookie or an explicitly supplied bearer token."""
    try:
        if bearer_token and not bearer_token.startswith("eyJ"):
            # Not a JWT: a service account's token, looked up by hash, carrying its own
            # capabilities. It is accepted here and nowhere else in the session path.
            principal = await _load_service_token(db, bearer_token)
            if principal is None:
                raise _unauthorized()
            user, capabilities = principal
            request.state.service_capabilities = capabilities
            request.state.service_token = True
            return user
        token = bearer_token or request.cookies.get(access_cookie_name(), "")
        return await _load_user_from_token(token, expected_type="access", db=db)
    except HTTPException as refusal:
        if refusal.status_code != status.HTTP_401_UNAUTHORIZED:
            raise
        # The credential is about to be called bad. Before that reaches the caller, check the
        # database can answer at all: when it cannot, the honest answer is the outage one the
        # rest of the API already gives, and the failure is raised so that one handler shapes
        # it rather than a second copy of the body living here.
        failure = await _database_failure(db)
        if failure is not None:
            raise failure from refusal
        raise


async def get_current_user(
    request: Request,
    user: User = Depends(get_authenticated_user),
) -> User:
    if user.access_expires_at is not None and user.access_expires_at <= datetime.now(UTC).replace(
        tzinfo=None
    ):
        # A contractor whose end date has passed loses access on the next request, without
        # anybody having to remember to switch the account off.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This account has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if user.must_change_password and request.url.path not in {
        "/api/v1/auth/change-password",
        "/api/v1/auth/me",
        "/api/v1/auth/logout",
    }:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "password_change_required",
                "message": "Change the temporary password before using the application",
            },
        )
    return user


async def get_current_user_media(
    request: Request,
    bearer_token: str | None = Depends(oauth2_scheme_optional),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Require a short-lived media cookie/token; media credentials never go in URLs."""
    token = request.cookies.get(media_cookie_name(), "") or bearer_token or ""
    payload = decode_token_payload(token, expected_type="media")
    user = await _load_user_from_token(token, expected_type="media", db=db)
    if user.must_change_password:
        raise HTTPException(status_code=403, detail="Password change required")
    request.state.media_expires_at = datetime.fromtimestamp(float(payload["exp"]), UTC)
    request.state.media_session_id = str(payload.get("sid", ""))
    return user


async def get_setup_user(
    request: Request,
    bearer_token: str | None = Depends(oauth2_scheme_optional),
    db: AsyncSession = Depends(get_db),
) -> User:
    """The account behind a TOTP enrolment token, and nothing more."""
    token = bearer_token or request.cookies.get(setup_cookie_name(), "")
    user = await _load_user_from_token(token, expected_type="totp_setup", db=db)
    return user


# A refusal is worth recording once, not once per request: a logged-in account that keeps
# asking for something it may not have must not be able to fill the audit table.
_DENIAL_AUDIT_WINDOW = timedelta(minutes=1)
_denial_audit_seen: dict[tuple[int, str, str, str], datetime] = {}


def reset_denial_throttle() -> None:
    """Forget the recent refusals. Used by tests that need a clean window."""
    _denial_audit_seen.clear()


async def _record_denial(db: AsyncSession, request: Request, user: User, requirement: str) -> None:
    from app.core.rate_limit import get_client_ip
    from app.db.audit import add_audit_event, hash_identifier

    now = datetime.now(UTC)
    # The method belongs in the key: the same path answers GET and POST differently, so a
    # refusal of one must not silence the record of the other inside the throttle window.
    key = (user.id, requirement, request.method, request.url.path)
    last = _denial_audit_seen.get(key)
    if last is not None and now - last < _DENIAL_AUDIT_WINDOW:
        return
    _denial_audit_seen[key] = now
    if len(_denial_audit_seen) > 5000:  # bounded: this is a throttle, not a log
        _denial_audit_seen.clear()
    await add_audit_event(
        db,
        "auth.denied",
        actor_user_id=user.id,
        target_type="permission",
        target_id=requirement,
        ip_hash=hash_identifier(get_client_ip(request)),
        details={"path": request.url.path, "method": request.method, "role": user.role},
    )
    await db.commit()


def require_capability(capability: str):
    """Ask what the account may do, not what it is called.

    The routes checked role names, so the capability table and the API could disagree: the
    matrix said an HSE officer resolves violations and the route answered 403 because it only
    knew "admin" and "supervisor". One table, one answer.
    """
    from app.core.roles import normalise_role

    async def dependency(
        request: Request,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> User:
        await _enforce_capability(db, request, user, capability)
        # A service token may only use the capabilities it was issued for, even when its
        # account's role would allow more.
        issued = getattr(request.state, "service_capabilities", None)
        if issued is not None and capability not in issued:
            await _record_denial(db, request, user, f"token:{capability}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This token was not issued for that action",
            )
        if not normalise_role(user.role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions"
            )
        return user

    return dependency


async def _enforce_capability(
    db: AsyncSession, request: Request, user: User, capability: str
) -> None:
    """One answer for "may this account do this", used by both credential kinds."""
    from app.core.roles import (
        can,
        normalise_role,
        requires_portfolio,
        requires_site,
        requires_zone,
    )

    if not can(user.role, capability) or not normalise_role(user.role):
        await _record_denial(db, request, user, capability)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions"
        )
    # Scope before role: a role that cannot mean anything without a site, or a site and a zone,
    # is refused rather than quietly treated as installation-wide.
    if requires_site(user.role) and user.site_id is None:
        await _record_denial(db, request, user, "scope:site")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has no site scope; assign one before it can act",
        )
    if requires_zone(user.role) and not (user.zone or "").strip():
        await _record_denial(db, request, user, "scope:zone")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has no zone scope; assign one before it can act",
        )
    if requires_portfolio(user.role) and not (user.portfolio or "").strip():
        # The role promised a portfolio; without one it used to read the whole installation.
        await _record_denial(db, request, user, "scope:portfolio")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has no portfolio scope; assign one before it can act",
        )


def require_media_capability(capability: str):
    """The media-credential twin of ``require_capability``.

    Live video is authenticated with the short-lived media cookie, so a streaming route cannot
    use the access-cookie dependency. It still asks the same question the permission table
    publishes: an account without ``view_live`` has no route to a camera, whatever its role is
    called. Without this the capability was published, rendered in the console, and enforced
    nowhere.
    """

    async def dependency(
        request: Request,
        user: User = Depends(get_current_user_media),
        db: AsyncSession = Depends(get_db),
    ) -> User:
        await _enforce_capability(db, request, user, capability)
        issued = getattr(request.state, "service_capabilities", None)
        if issued is not None and capability not in issued:
            await _record_denial(db, request, user, f"token:{capability}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This token was not issued for that action",
            )
        return user

    return dependency


def require_roles(*roles: str):
    from app.core.roles import normalise_role

    allowed = {normalise_role(role) for role in roles}

    async def dependency(
        request: Request,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> User:
        if normalise_role(user.role) not in allowed:
            await _record_denial(db, request, user, "role:" + ",".join(sorted(allowed)))
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions"
            )
        return user

    return dependency


async def _load_service_token(db: AsyncSession, raw: str) -> tuple[User, set[str]] | None:
    """Resolve a service account token: its account, and exactly what it was issued for.

    Only the hash is stored, so a copy of the database cannot be replayed against the API. A
    revoked or expired token resolves to nothing, and the account behind it must still be
    active for the token to work at all.
    """
    import hashlib
    import json

    from sqlalchemy import select

    from app.db.models import ServiceAccountToken

    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    row = (
        await db.execute(
            select(ServiceAccountToken).where(ServiceAccountToken.token_hash == digest)
        )
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        return None
    now = datetime.now(UTC).replace(tzinfo=None)
    if row.expires_at is not None and row.expires_at <= now:
        return None
    user = await db.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    try:
        capabilities = set(json.loads(row.capabilities or "[]"))
    except ValueError:
        return None
    # Written on its own short session: get_db never commits a read, so assigning this on the
    # request's row was rolled back and the column stayed stale. The session is built from this
    # session's own bind, not the process-wide factory: a test or a deployment can point the
    # application factory at a different database than the one the request is using, and the
    # touch then landed somewhere else (or nowhere) while the row stayed null. Best-effort,
    # like the read audit row - a failed touch must not fail authentication.
    try:
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

        if db.bind is not None:
            factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
            async with factory() as session:
                await session.execute(
                    ServiceAccountToken.__table__.update()
                    .where(ServiceAccountToken.id == row.id)
                    .values(last_used_at=now)
                )
                await session.commit()
    except Exception:  # noqa: BLE001 - a stale touch is not an authentication failure
        pass
    return user, capabilities
