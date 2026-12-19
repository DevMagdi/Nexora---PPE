"""Keep credentials out of log lines without silencing the logger that produced them.

The application talks to services that carry a secret inside the URL itself: a Telegram bot
token lives in the request path (`/bot<id>:<token>/sendPhoto`), an RTSP source can carry
`user:password@`, and a webhook can carry a token in its query string. The HTTP client logs the
request line at INFO, so on a customer install a usable credential ends up in a text file that
everyone with shell access can read.

Muting the client would hide the next problem with it. So the filter rewrites the record's
message before the handler formats it: the scheme, host, path shape and status stay, and the
secret becomes a fixed marker. A redacted URL is still evidence that the call happened.

The patterns are deliberately narrow. A redactor that eats too much makes an incident
unreadable, and one that guesses wrong about a secret shape leaves the secret in place.
"""

from __future__ import annotations

import logging
import re

REDACTED = "***REDACTED***"

# Telegram bot API: the token sits in the path, between "bot" and the method name.
_TELEGRAM_BOT = re.compile(r"(/bot)(\d+):[A-Za-z0-9_-]{10,}(/)")
# Any userinfo inside a URL, which is how RTSP and HTTP credentials travel. The whole userinfo
# goes, not just the password: a camera credential is one thing, and the camera client's own
# contract is that neither half reaches a log line.
_URL_USERINFO = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)(?P<userinfo>[^/\s@]+)@")
# Query parameters whose value is a credential. Case-insensitive, and the value ends at & or #.
_SECRET_QUERY = re.compile(
    r"(?i)(?P<key>[?&](?:token|access_token|api_key|apikey|key|secret|password|passwd|sig|signature)=)"
    r"(?P<value>[^&\s#\"']+)"
)
# Bearer and Basic authorization values, in a header dump or an error message.
_AUTH_HEADER = re.compile(
    r"(?i)(?P<key>authorization[\"']?\s*[:=]\s*[\"']?)(?P<scheme>bearer|basic)\s+"
    r"(?P<value>[A-Za-z0-9._~+/=-]+)"
)


def _redact_arg(arg: object) -> object:
    """Redact one formatting argument, whatever type the caller passed.

    httpx logs its request line as `logger.info('HTTP Request: %s %s ...', method, url, ...)`
    and passes an `httpx.URL`, not a string, so a string-only check would leave the token in
    the line that matters most. Anything that is not a plain number is rendered and redacted;
    numbers are left alone because `%d` refuses a string.
    """
    if isinstance(arg, str):
        return redact(arg)
    if isinstance(arg, (int, float, bool)) or arg is None:
        return arg
    if isinstance(arg, bytes):
        rendered = arg.decode("latin-1")
        cleaned = redact(rendered)
        return cleaned.encode("latin-1") if cleaned != rendered else arg
    rendered = str(arg)
    cleaned = redact(rendered)
    return cleaned if cleaned != rendered else arg


def redact(text: str) -> str:
    """Return the text with every recognised credential replaced by the marker."""
    if not text:
        return text
    text = _TELEGRAM_BOT.sub(lambda m: f"{m.group(1)}{m.group(2)}:{REDACTED}{m.group(3)}", text)
    text = _URL_USERINFO.sub(lambda m: f"{m.group('scheme')}{REDACTED}@", text)
    text = _SECRET_QUERY.sub(lambda m: f"{m.group('key')}{REDACTED}", text)
    text = _AUTH_HEADER.sub(lambda m: f"{m.group('key')}{m.group('scheme')} {REDACTED}", text)
    return text


class RedactSecretsFilter(logging.Filter):
    """Rewrite a record's message in place, keeping the logger's own level and name.

    The record is formatted by the handler afterwards, so the substitution has to happen on the
    record's msg and args rather than on the final string. Args are redacted one by one so a
    lazily formatted message (`logger.info("call %s", url)`) is covered as well.
    """

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003 - the stdlib names it
        try:
            if isinstance(record.msg, str):
                record.msg = redact(record.msg)
            if record.args:
                if isinstance(record.args, tuple):
                    record.args = tuple(_redact_arg(arg) for arg in record.args)
                elif isinstance(record.args, dict):
                    record.args = {key: _redact_arg(value) for key, value in record.args.items()}
        except Exception:  # pragma: no cover - a filter must never break logging
            return True
        return True


def _attach(target: logging.Logger | logging.Handler) -> None:
    """Give a logger or handler the filter, once."""
    if not any(isinstance(item, RedactSecretsFilter) for item in target.filters):
        target.addFilter(RedactSecretsFilter())


def install_secret_filter(*logger_names: str) -> None:
    """Attach the filter to each named logger and to every root handler, once.

    A filter on a logger sees only that logger's own records: `httpx` logs on `httpx`, but
    `httpcore` logs on children such as `httpcore.connection`, which a filter on the parent
    never reaches. A filter on a handler sees every record that arrives there, so the root
    handler covers the third-party loggers whose child names change between releases. The
    named loggers keep their own filter for libraries that set `propagate = False`.
    """
    for name in logger_names or ("httpx", "httpcore", "uvicorn.access"):
        _attach(logging.getLogger(name))
    for handler in list(logging.getLogger().handlers):
        _attach(handler)
