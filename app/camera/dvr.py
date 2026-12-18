"""DVR channels as a first-class source.

Egyptian factories mostly run analogue cameras into a DVR, and they will not replace
those cameras for us. The product therefore has to take a channel off the DVR they
already own, over RTSP, from the **main** stream.

Why the main stream is not a preference but a requirement: at 10 m a 6 mm lens puts a
person at roughly 350 px on a 1080p main stream and roughly 131 px on the DVR's D-sub
substream. Detection recall falls sharply with person size, so ingesting the substream
silently moves every detection into the weak band while the dashboard looks healthy.

Measured, with denominators, in docs/ACCURACY.md: on the CC BY 4.0 construction-site-safety
v30 test split (82 images, 174 labelled person boxes) the shipped checkpoint found 95 of
106 people 150 px tall or more, and 26 of the 68 below 150 px (17 of 26 at 80-150 px, 7 of
22 at 40-80 px, 2 of 20 under 40 px). The same bands cannot be measured on the GSNVB
benchmark, whose test split holds only 6 person boxes at 80-150 px and 3 at 40-80 px.
Earlier versions of this comment quoted 0.54 / 0.27 / 0.14 with no dataset, method or
denominator; those figures were not reproducible and are replaced by the ones above.

Each vendor hides its two streams behind a different path. Nobody on site should have
to know these; the configuration form asks for the DVR address and the channel number
and the product builds the path, always on the main stream unless someone explicitly
chooses otherwise for a specific reason.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit, urlunsplit

MAIN_STREAM = "main"
SUB_STREAM = "sub"
STREAM_PROFILES = (MAIN_STREAM, SUB_STREAM)

DEFAULT_DVR_PORT = 554


@dataclass(frozen=True)
class DvrVendor:
    """One DVR/NVR family and the two RTSP path templates that select its streams.

    Adding a family is one entry in this table and nothing else: the templates are
    filled with the channel number, so no code has to know the vendor exists.
    """

    key: str
    label: str
    note: str
    main_path: str
    sub_path: str
    # The sub-brands this family covers, named in the form so an installer standing in
    # front of a HiLook or a CP Plus box can see his device before opening anything.
    covers: str = ""
    # What the vendor does on the wire that an installer will meet. Kept next to the
    # paths so the emulator and the product agree about the same family.
    auth: str = "digest"
    sends_date: bool = True


VENDORS: dict[str, DvrVendor] = {
    "hikvision": DvrVendor(
        key="hikvision",
        label="Hikvision / HiLook / Ezviz (DVR أو NVR)",
        note=(
            "القناة 1 = /Streaming/Channels/101 على البث الرئيسي و102 على الفرعي. "
            "المصادقة Digest، والجهاز يعلن ساعته في رده."
        ),
        main_path="/Streaming/Channels/{ch_main}",
        sub_path="/Streaming/Channels/{ch_sub}",
        covers="HiLook وEzviz",
        auth="digest",
        sends_date=True,
    ),
    "dahua": DvrVendor(
        key="dahua",
        label="Dahua / CP Plus / جراند ستريم (XVR أو NVR)",
        note=(
            "القناة تُحدَّد في الاستعلام: subtype=0 رئيسي وsubtype=1 فرعي. "
            "المصادقة Basic، والجهاز لا يعلن ساعته، لذلك يظهر فرق التوقيت غير معروف."
        ),
        main_path="/cam/realmonitor?channel={ch}&subtype=0",
        sub_path="/cam/realmonitor?channel={ch}&subtype=1",
        covers="CP Plus وGrandstream",
        auth="basic",
        sends_date=False,
    ),
    "uniview": DvrVendor(
        key="uniview",
        label="Uniview (UNV)",
        note=(
            "القناة 1 = /media/video1 رئيسي و/media/video2 فرعي. "
            "المصادقة Digest، والجهاز يعلن ساعته في رده."
        ),
        main_path="/media/video{video_main}",
        sub_path="/media/video{video_sub}",
        covers="UNV",
        auth="digest",
        sends_date=True,
    ),
}

DVR_VENDOR_KEYS = tuple(VENDORS)


def is_dvr_vendor(vendor: str | None) -> bool:
    return bool(vendor) and vendor in VENDORS


def dvr_path(vendor: str, channel: int, profile: str) -> str:
    """The path (and query, where the vendor puts the channel there) for one profile."""
    spec = VENDORS.get(vendor)
    if spec is None:
        raise ValueError(f"Unknown DVR vendor: {vendor!r}")
    if not isinstance(channel, int) or isinstance(channel, bool) or not 1 <= channel <= 64:
        raise ValueError("DVR channel must be a whole number between 1 and 64")
    if profile not in STREAM_PROFILES:
        raise ValueError(f"Unknown stream profile: {profile!r}")
    template = spec.main_path if profile == MAIN_STREAM else spec.sub_path
    return template.format(
        ch=channel,
        ch_main=f"{channel}01",
        ch_sub=f"{channel}02",
        video_main=channel * 2 - 1,
        video_sub=channel * 2,
    )


def build_dvr_uri(
    vendor: str, host: str, port: int | None, channel: int, profile: str = MAIN_STREAM
) -> str:
    """Build the exact RTSP URL a DVR channel is opened with, without credentials."""
    host = (host or "").strip()
    if not host:
        raise ValueError("DVR address is required")
    if "://" in host or "/" in host:
        raise ValueError("DVR address is a host name or IP, without a scheme or path")
    port = DEFAULT_DVR_PORT if port is None else int(port)
    if not 1 <= port <= 65535:
        raise ValueError("DVR port must be between 1 and 65535")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    path_and_query = dvr_path(vendor, channel, profile)
    path, _, query = path_and_query.partition("?")
    return urlunsplit(("rtsp", f"{host}:{port}", path, query, ""))


def dvr_uri_for_existing(existing_uri: str, vendor: str, channel: int, profile: str) -> str:
    """Re-derive a DVR channel URL, keeping the authority already stored on the row."""
    parsed = urlsplit(existing_uri)
    if not parsed.hostname:
        raise ValueError("Stored DVR address is missing a host")
    host = parsed.hostname
    return build_dvr_uri(vendor, host, parsed.port or DEFAULT_DVR_PORT, channel, profile)


def dvr_fields_match(uri: str, vendor: str, channel: int, profile: str) -> bool:
    """True when ``uri`` is exactly the URL those three fields describe."""
    parsed = urlsplit(uri)
    try:
        expected = dvr_path(vendor, channel, profile)
    except ValueError:
        return False
    expected_path, _, expected_query = expected.partition("?")
    query_matches = sorted(parse_qsl(parsed.query)) == sorted(parse_qsl(expected_query))
    return parsed.path == expected_path and query_matches


@dataclass(frozen=True)
class DvrChannel:
    vendor: str
    channel: int
    profile: str


def read_dvr_uri(uri: str) -> DvrChannel | None:
    """Recognise a DVR channel URL, so an existing camera can show its real profile.

    A camera added before this form existed is just an RTSP URL. If it happens to be a
    vendor channel URL, the product can say which profile it is on instead of leaving
    an operator to guess whether the picture is the main stream.
    """
    parsed = urlsplit(uri)
    query = dict(parse_qsl(parsed.query))
    for vendor in VENDORS:
        for channel in range(1, 65):
            for profile in STREAM_PROFILES:
                if dvr_fields_match(uri, vendor, channel, profile):
                    return DvrChannel(vendor=vendor, channel=channel, profile=profile)
    if "subtype" in query and "channel" in query:
        return None
    return None


def detect_stream_profile(uri: str) -> str | None:
    """Best-effort profile of a plain RTSP URL: "main", "sub", or None when unknown.

    Only used to warn. The measured frame size is the authoritative check.
    """
    channel = read_dvr_uri(uri)
    return channel.profile if channel else None


__all__ = [
    "DEFAULT_DVR_PORT",
    "DVR_VENDOR_KEYS",
    "MAIN_STREAM",
    "STREAM_PROFILES",
    "SUB_STREAM",
    "DvrChannel",
    "DvrVendor",
    "VENDORS",
    "build_dvr_uri",
    "detect_stream_profile",
    "dvr_fields_match",
    "dvr_path",
    "dvr_uri_for_existing",
    "is_dvr_vendor",
    "read_dvr_uri",
]
