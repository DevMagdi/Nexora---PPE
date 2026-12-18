from __future__ import annotations

import logging
import sys

from app.core.log_redaction import RedactSecretsFilter, install_secret_filter


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(formatter)
    # This logger does not propagate, so its records never reach the root handler's filter.
    handler.addFilter(RedactSecretsFilter())
    logger.addHandler(handler)
    logger.propagate = False
    return logger


def configure_root_logger(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    # The HTTP client logs the full request line at INFO, and a Telegram bot token, an RTSP
    # password or a webhook secret can be part of that line. Redact rather than silence: the
    # call still shows up in the log, without the credential that makes it usable.
    install_secret_filter()
