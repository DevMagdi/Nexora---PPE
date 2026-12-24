"""Cross-site request forgery, for every request that changes something.

The session cookie is SameSite=Strict, which stops most cross-site writes, but a cookie alone
is not proof the request came from our own page: same-site subdomains, older browsers, and a
proxied deployment all break that assumption. So every unsafe method also has to echo a
random token that is readable by our page and unreadable by another origin.

The token is a cookie the page can read (not HttpOnly, on purpose: the page has to send it
back in a header) and a header the page sets. An attacker's form post carries the cookie but
cannot read it to set the header, so the two do not match.

This runs regardless of APP_ENV: the test stack is where the flow is exercised, and a check
that only exists in production is a check nobody has run.
"""

from __future__ import annotations

import hmac
import secrets

from fastapi import Request, Response

CSRF_COOKIE = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# The sign-in request cannot carry a token yet: the browser has no page of ours to read one
# from. It is protected by the origin check in the middleware instead.
EXEMPT_PATHS = frozenset({"/api/v1/auth/login"})
COOKIE_MAX_AGE = 60 * 60 * 12


def new_token() -> str:
    return secrets.token_urlsafe(32)


def request_is_secure(request: Request) -> bool:
    """Whether this request arrived over HTTPS, whatever APP_ENV says."""
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
    return forwarded == "https"


def set_csrf_cookie(response: Response, request: Request, token: str | None = None) -> str:
    value = token or new_token()
    response.set_cookie(
        key=CSRF_COOKIE,
        value=value,
        max_age=COOKIE_MAX_AGE,
        httponly=False,
        secure=request_is_secure(request),
        samesite="strict",
        path="/",
    )
    return value


def verify(request: Request) -> bool:
    """The header must equal the cookie, and both must be present."""
    cookie = request.cookies.get(CSRF_COOKIE, "")
    header = request.headers.get(CSRF_HEADER, "")
    if not cookie or not header:
        return False
    return hmac.compare_digest(cookie, header)


def needs_check(request: Request) -> bool:
    return request.method in UNSAFE_METHODS and request.url.path not in EXEMPT_PATHS


__all__ = [
    "COOKIE_MAX_AGE",
    "CSRF_COOKIE",
    "CSRF_HEADER",
    "EXEMPT_PATHS",
    "UNSAFE_METHODS",
    "needs_check",
    "new_token",
    "request_is_secure",
    "set_csrf_cookie",
    "verify",
]
