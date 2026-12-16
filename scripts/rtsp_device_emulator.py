"""A vendor-faithful RTSP front end, so a DVR family can be proven without the box.

The product must work when an installer points it at the DVR the plant already owns. The
paths are the easy part; what actually breaks ingest in the field is the handshake:

- Hikvision challenges RTSP with **digest** auth. A client that only knows how to answer
  basic gets a 401 loop, and the operator sees "camera offline" with a picture that never
  arrives.
- Dahua accepts basic auth, and its substream is often 4:3 (704x480) rather than a
  smaller 16:9, so the resolution the product measures is not a simple scale of the main
  stream.
- Devices differ on whether they send a `Date` header at all, which decides whether clock
  drift can be measured or must be reported as unknown.

This module is a small RTSP-aware proxy in front of a media server. It answers the
device's handshake itself (challenge, verify, then relay), so the client is talking to
something that behaves like the vendor on the wire, and the media still comes from a real
RTSP server behind it.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import format_datetime

from app.camera.dvr import VENDORS


@dataclass(frozen=True)
class DeviceProfile:
    """What one vendor family does on the wire that a client must cope with."""

    name: str
    realm: str
    auth: str  # "digest" | "basic" | "none"
    sends_date: bool
    # Sent instead of the real device clock when a test needs a known drift.
    clock_offset_seconds: float = 0.0


# The realms a real device answers with. They are the only per-device detail the
# emulator adds; everything else comes from the product's own vendor table, so the two
# cannot drift apart.
_REALMS = {
    "hikvision": "IP Camera(C0570)",
    "dahua": "Login to 5K0A1B2C3D4E",
    "uniview": "Uniview-IPC",
}

PROFILES: dict[str, DeviceProfile] = {
    key: DeviceProfile(
        name=vendor.label.split(" /")[0],
        realm=_REALMS.get(key, vendor.label),
        auth=vendor.auth,
        sends_date=vendor.sends_date,
    )
    for key, vendor in VENDORS.items()
}


@dataclass
class EmulatedDevice:
    """One emulated DVR channel, listening on its own port in front of a media server."""

    profile: DeviceProfile
    upstream_host: str
    upstream_port: int
    username: str
    password: str
    listen_port: int = 0
    # The media this device serves, inside the media server behind it. The vendor path a
    # client asks for is mapped here, so one media server can stand behind three devices
    # that each believe they own a different URL.
    upstream_path: str = ""
    _server: asyncio.AbstractServer | None = field(default=None, repr=False)
    challenges: int = 0
    authorized_requests: int = 0
    rejected_requests: int = 0

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.listen_port or 0)
        sockets = self._server.sockets or []
        self.listen_port = sockets[0].getsockname()[1]
        return self.listen_port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # -- handshake --------------------------------------------------------

    def _digest_challenge(self, nonce: str) -> str:
        return (
            f'Digest realm="{self.profile.realm}", qop="auth", '
            f'nonce="{nonce}", opaque="mantik", algorithm=MD5'
        )

    def _digest_ok(self, header: str, method: str, uri: str, nonce: str) -> bool:
        def field_value(name: str) -> str:
            match = re.search(rf'{name}="?([^",]+)"?', header)
            return match.group(1) if match else ""

        username = field_value("username")
        response = field_value("response")
        if username != self.username or not response:
            return False
        ha1 = hashlib.md5(f"{username}:{self.profile.realm}:{self.password}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
        qop = field_value("qop")
        if qop:
            expected = hashlib.md5(
                f"{ha1}:{nonce}:{field_value('nc')}:{field_value('cnonce')}:{qop}:{ha2}".encode()
            ).hexdigest()
        else:
            expected = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()
        return secrets.compare_digest(expected, response)

    def _basic_ok(self, header: str) -> bool:
        try:
            encoded = header.split(" ", 1)[1].strip()
            decoded = base64.b64decode(encoded).decode()
        except Exception:
            return False
        return secrets.compare_digest(decoded, f"{self.username}:{self.password}")

    def _authorised(self, header: str, method: str, uri: str, nonce: str) -> bool:
        if self.profile.auth == "none":
            return True
        if not header:
            return False
        if header.lower().startswith("digest "):
            return self._digest_ok(header, method, uri, nonce)
        if header.lower().startswith("basic "):
            return self._basic_ok(header)
        return False

    def _response(self, status: str, cseq: str, extra: str = "") -> bytes:
        lines = [f"RTSP/1.0 {status}", f"CSeq: {cseq}"]
        if self.profile.sends_date:
            device_now = datetime.now(UTC) + __import__("datetime").timedelta(
                seconds=self.profile.clock_offset_seconds
            )
            lines.append(f"Date: {format_datetime(device_now, usegmt=True)}")
        if extra:
            lines.extend(extra.splitlines())
        lines.append("Server: DVR-Emulation")
        return ("\r\n".join(lines) + "\r\n\r\n").encode()

    @staticmethod
    def _header(block: bytes, name: str) -> str:
        for line in block.decode("latin-1").splitlines()[1:]:
            key, _, value = line.partition(":")
            if key.strip().lower() == name.lower():
                return value.strip()
        return ""

    # -- proxy ------------------------------------------------------------

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonce = secrets.token_hex(16)
        upstream_writer: asyncio.StreamWriter | None = None
        try:
            while True:
                block = await reader.readuntil(b"\r\n\r\n")
                if not block:
                    return
                first_line = block.decode("latin-1").splitlines()[0]
                method, uri = (first_line.split(" ") + ["", ""])[:2]
                cseq = self._header(block, "cseq") or "0"
                authorization = self._header(block, "authorization")

                if not self._authorised(authorization, method, uri, nonce):
                    self.challenges += 1
                    if self.profile.auth == "digest":
                        challenge = self._digest_challenge(nonce)
                    elif self.profile.auth == "basic":
                        challenge = f'Basic realm="{self.profile.realm}"'
                    else:
                        challenge = ""
                    writer.write(
                        self._response(
                            "401 Unauthorized",
                            cseq,
                            f"WWW-Authenticate: {challenge}" if challenge else "",
                        )
                    )
                    await writer.drain()
                    continue

                self.authorized_requests += 1
                if upstream_writer is not None:
                    # Already authenticated on this connection: relay the rest of the
                    # dialogue untouched, including the interleaved media.
                    upstream_writer.write(block)
                    await upstream_writer.drain()
                    await self._relay(reader, upstream_writer)
                    return
                if upstream_writer is None:
                    upstream_reader, upstream_writer = await asyncio.open_connection(
                        self.upstream_host, self.upstream_port
                    )
                    asyncio.create_task(self._pump_upstream(upstream_reader, writer))

                # The upstream media server has no idea about this credential, and the
                # client's Authorization header is not meant for it.
                lines = block.split(b"\r\n")
                lines = [line for line in lines if not line.lower().startswith(b"authorization:")]
                if self.upstream_path and lines:
                    parts = lines[0].split(b" ")
                    if len(parts) >= 3:
                        parts[1] = (
                            f"rtsp://{self.upstream_host}:{self.upstream_port}/"
                            f"{self.upstream_path}".encode()
                        )
                        lines[0] = b" ".join(parts)
                upstream_writer.write(b"\r\n".join(lines))
                await upstream_writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        finally:
            if upstream_writer is not None:
                upstream_writer.close()
            writer.close()

    @staticmethod
    async def _pump_upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Relay the media server's answers untouched, including interleaved media."""
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                writer.write(data)
                await writer.drain()
        except (ConnectionResetError, BrokenPipeError):
            pass

    async def _relay(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                writer.write(data)
                await writer.drain()
        except (ConnectionResetError, BrokenPipeError):
            pass


async def start_device(
    vendor: str,
    upstream_port: int,
    username: str,
    password: str,
    upstream_path: str = "",
    clock_offset_seconds: float = 0.0,
    listen_port: int = 0,
) -> EmulatedDevice:
    """Start one emulated device in front of the media server on ``upstream_port``."""
    profile = PROFILES[vendor]
    if clock_offset_seconds:
        profile = DeviceProfile(
            name=profile.name,
            realm=profile.realm,
            auth=profile.auth,
            sends_date=profile.sends_date,
            clock_offset_seconds=clock_offset_seconds,
        )
    device = EmulatedDevice(
        profile=profile,
        upstream_host="127.0.0.1",
        upstream_port=upstream_port,
        username=username,
        password=password,
        upstream_path=upstream_path,
        listen_port=listen_port,
    )
    await device.start()
    return device


__all__ = ["PROFILES", "DeviceProfile", "EmulatedDevice", "start_device"]
