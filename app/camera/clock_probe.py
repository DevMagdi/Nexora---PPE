"""How far is the device's clock from the server's?

Every timestamp this product writes comes from the server. If the DVR's clock is four
minutes off, the frame it hands over was captured four minutes before the server thinks
it was, and every row in a shift report carries that error. Handed to a Ministry of
Labour inspector, a report whose times drift against the camera's own footage is a
report that gets questioned.

The probe reads the `Date` header of the device's own RTSP answer. It needs no
credentials and no vendor SDK: an RTSP server answers a DESCRIBE even when it refuses
it with 401, and the refusal still carries the device's clock. When a device does not
send the header, the honest answer is "unknown", and the product says that instead of
inventing a drift of zero.
"""

from __future__ import annotations

import asyncio
import ssl
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

from app.core.logging import get_logger

logger = get_logger(__name__)

_MAX_HEADER_BYTES = 8192
_DEFAULT_PORTS = {"rtsp": 554, "rtsps": 322}


def _describe_uri(uri: str) -> str:
    """The URI without userinfo: the probe never sends a password."""
    parsed = urlsplit(uri)
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if parsed.port:
        host = f"{host}:{parsed.port}"
    return urlunsplit((parsed.scheme, host, parsed.path or "/", parsed.query, ""))


def parse_rtsp_date(headers: str) -> datetime | None:
    """Pull the device clock out of a raw RTSP header block."""
    for line in headers.splitlines():
        name, _, value = line.partition(":")
        if name.strip().lower() != "date":
            continue
        try:
            parsed = parsedate_to_datetime(value.strip())
        except (TypeError, ValueError):
            return None
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    return None


async def probe_rtsp_clock(uri: str, timeout: float = 4.0) -> datetime | None:
    """The device's own clock as it reports it, or None when it does not say."""
    parsed = urlsplit(uri)
    host = parsed.hostname
    if not host or parsed.scheme not in _DEFAULT_PORTS:
        return None
    port = parsed.port or _DEFAULT_PORTS[parsed.scheme]
    request = (
        f"DESCRIBE {_describe_uri(uri)} RTSP/1.0\r\n"
        "CSeq: 1\r\n"
        "User-Agent: Mantik-PPE\r\n"
        "Accept: application/sdp\r\n\r\n"
    ).encode()
    context = ssl.create_default_context() if parsed.scheme == "rtsps" else None
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=context), timeout=timeout
        )
        writer.write(request)
        await asyncio.wait_for(writer.drain(), timeout=timeout)
        raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout)
        if len(raw) > _MAX_HEADER_BYTES:
            return None
        return parse_rtsp_date(raw.decode("latin-1"))
    except (TimeoutError, asyncio.IncompleteReadError, OSError, ssl.SSLError) as exc:
        logger.debug("RTSP clock probe failed (%s)", type(exc).__name__)
        return None
    except Exception as exc:  # a malformed answer is not a reason to fail a camera
        logger.debug("RTSP clock probe failed (%s)", type(exc).__name__)
        return None
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


def drift_seconds(device_time: datetime, server_time: datetime | None = None) -> float:
    """Positive means the device clock is ahead of the server."""
    server = server_time or datetime.now(UTC)
    if device_time.tzinfo is None:
        device_time = device_time.replace(tzinfo=UTC)
    if server.tzinfo is None:
        server = server.replace(tzinfo=UTC)
    return (device_time - server).total_seconds()


__all__ = ["drift_seconds", "parse_rtsp_date", "probe_rtsp_clock"]
