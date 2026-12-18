"""A credential inside a URL must not reach a log line, and the call must still be readable."""

from __future__ import annotations

import logging

import httpx

from app.core.log_redaction import (
    REDACTED,
    RedactSecretsFilter,
    install_secret_filter,
    redact,
)

# A real-shaped bot token: numeric id, colon, 35 characters. Not a live token.
TOKEN = "9263897263:AAF3mkOeWXkFIfVK453sW7MAbX1j1MWV6xE"


def test_telegram_bot_token_in_the_request_path_is_redacted() -> None:
    line = f'HTTP Request: POST https://api.telegram.org/bot{TOKEN}/sendPhoto "HTTP/1.1 200 OK"'
    cleaned = redact(line)
    assert TOKEN not in cleaned
    assert "AAF3mkOeWXkFIfVK453sW7MAbX1j1MWV6xE" not in cleaned
    # The shape survives: still obviously a Telegram sendPhoto that returned 200.
    assert "api.telegram.org/bot9263897263:" in cleaned
    assert "/sendPhoto" in cleaned
    assert "200 OK" in cleaned


def test_rtsp_password_is_redacted_and_the_host_survives() -> None:
    cleaned = redact(
        "opening source rtsp://admin:SuperSecret1@10.0.0.14:554/Streaming/Channels/101"
    )
    assert "SuperSecret1" not in cleaned
    assert "rtsp://admin:" in cleaned
    assert "10.0.0.14:554" in cleaned


def test_webhook_query_secret_is_redacted() -> None:
    cleaned = redact("POST https://hooks.example.com/alert?token=abc123secret&plant=steel")
    assert "abc123secret" not in cleaned
    assert "plant=steel" in cleaned


def test_authorization_header_value_is_redacted() -> None:
    cleaned = redact(
        "request failed headers={'Authorization': 'Bearer eyJhbGciOiJIUzI1NiJ9.abc.def'}"
    )
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "Bearer" in cleaned


def test_a_message_without_a_secret_is_untouched() -> None:
    line = "cam=3 dets=[('Person', 0.89)] model_ms=405.5"
    assert redact(line) == line


def test_the_filter_rewrites_lazy_args_too() -> None:
    record = logging.LogRecord(
        name="httpx",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="HTTP Request: POST %s",
        args=(f"https://api.telegram.org/bot{TOKEN}/sendMessage",),
        exc_info=None,
    )
    RedactSecretsFilter().filter(record)
    assert TOKEN not in record.getMessage()
    assert REDACTED in record.getMessage()


def test_a_url_object_argument_is_redacted() -> None:
    """httpx passes an ``httpx.URL``, not a str, so the arg check has to look past ``str``."""
    url = httpx.URL(f"https://api.telegram.org/bot{TOKEN}/sendPhoto")
    record = logging.LogRecord(
        name="httpx",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='HTTP Request: %s %s "%s %d %s"',
        args=("POST", url, "HTTP/1.1", 200, "OK"),
        exc_info=None,
    )
    RedactSecretsFilter().filter(record)
    rendered = record.getMessage()
    assert TOKEN not in rendered
    assert "api.telegram.org/bot9263897263:" in rendered
    assert "200 OK" in rendered


def test_a_real_httpx_request_line_is_redacted() -> None:
    """The line httpx actually emits, through the client, not a hand-built record."""
    logger = logging.getLogger("httpx")
    saved_level = logger.level
    saved_propagate = logger.propagate
    saved_disabled = logger.disabled
    saved_filters = logger.filters[:]
    saved_disable = logging.root.manager.disable
    captured: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record.getMessage())

    handler = Capture()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.disabled = False
    logger.propagate = False
    logging.disable(logging.NOTSET)
    # The camera client installs its own URL filter on this logger when it is constructed, and a
    # test that built one leaves it behind. Replace the list so this test sees its own filter.
    logger.filters = [RedactSecretsFilter()]
    try:
        transport = httpx.MockTransport(lambda request: httpx.Response(200))
        with httpx.Client(transport=transport) as client:
            client.post(f"https://api.telegram.org/bot{TOKEN}/sendPhoto", json={"chat_id": 1})
    finally:
        logger.removeHandler(handler)
        logger.filters = saved_filters
        logger.setLevel(saved_level)
        logger.propagate = saved_propagate
        logger.disabled = saved_disabled
        logging.disable(saved_disable)

    line = next((text for text in captured if "HTTP Request" in text), "")
    assert line, captured
    assert TOKEN not in line
    assert "api.telegram.org/bot9263897263:" in line
    assert "/sendPhoto" in line
    assert "200" in line


def test_a_child_logger_is_covered_through_the_root_handler() -> None:
    """httpcore logs on children such as ``httpcore.connection``, which a parent filter misses."""
    root = logging.getLogger()
    child = logging.getLogger("httpcore.connection")
    saved_handlers = root.handlers[:]
    saved_root_level = root.level
    saved_child_level = child.level
    captured: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record.getMessage())

    root.handlers = [Capture()]
    root.setLevel(logging.INFO)
    child.setLevel(logging.INFO)
    try:
        install_secret_filter()
        child.info("send: %s", f"b'POST /bot{TOKEN}/sendPhoto HTTP/1.1'")
    finally:
        root.handlers = saved_handlers
        root.setLevel(saved_root_level)
        child.setLevel(saved_child_level)
        for name in ("httpx", "httpcore", "uvicorn.access"):
            named = logging.getLogger(name)
            named.filters = [
                item for item in named.filters if not isinstance(item, RedactSecretsFilter)
            ]

    assert captured, "the child logger's record never reached the root handler"
    assert TOKEN not in captured[0]
    assert "/sendPhoto" in captured[0]


def test_numeric_arguments_still_format() -> None:
    """A redacted arg must not turn a number into a string that breaks ``%d``."""
    record = logging.LogRecord(
        name="app",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="cam=%d score=%.2f url=%s",
        args=(3, 0.89, f"https://api.telegram.org/bot{TOKEN}/sendPhoto"),
        exc_info=None,
    )
    RedactSecretsFilter().filter(record)
    rendered = record.getMessage()
    assert TOKEN not in rendered
    assert rendered.startswith("cam=3 score=0.89 ")
