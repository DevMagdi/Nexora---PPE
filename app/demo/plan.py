"""The demo dataset, generated rather than hand-written.

A fresh installation has one bootstrap administrator and nothing else: no site, no camera,
no event, no report. So the first thing a client sees is an empty dashboard, and the
screenshots that look good are browser fixtures, not a run of the product.

This module builds a believable Egyptian plastics factory as plain values: two sites, four
cameras with drawn work zones, a week of violations with evidence, camera-health events and
a few alert deliveries. Nothing here touches a database or a file, so the whole dataset can
be checked without one, and the same anchor always produces the same values.

Three decisions are worth stating because they are the ones a reviewer will ask about:

* **Everything that could leave the room is marked.** Site names end with the demo marker, the
  location line repeats it beside the registration numbers, every camera name starts with an
  asset tag that says DEMO, the evidence card says DEMO in large letters, and the card's file
  name starts with ``demo_`` so the CSV export carries it too. The camera tag is there because
  the dashboard and the violations table show a camera name and a zone and nothing else, and
  those are the two screens that get photographed; zone names stay in the plant's own idiom.
* **The clock is relative to the run.** The dashboard window is "the last 24 hours" and the
  shift report is a Cairo-local calendar day, so a dataset pinned to a fixed date is empty
  on every screen the next morning. The anchor defaults to the moment of the run; passing
  ``--anchor`` pins it and then two runs are byte-identical.
* **The person-size arithmetic is in the runbook, not here.** This module only decides what
  happened. How far a person must stand from a camera is ``scripts/ppe_pixel_budget.py``.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.alerts.arabic import format_drift, format_duration
from app.reports.shift import SHIFTS, shift_window

# Bumped when the dataset's shape changes, so an installation carrying an older batch is
# recognisable instead of being silently half-replaced.
DEMO_SEED_VERSION = 1

# One seed for the whole dataset. Changing it changes every confidence and every pick, which
# is why it is not derived from anything that moves.
DEMO_RNG_SEED = 20261217

# The label that has to survive a screenshot. Every site name ends with it and every site
# location repeats it beside the registration numbers, because those are the two places a
# client reads his own installation's identity. Camera names stay in the plant's own idiom:
# a hall called "صالة الإنتاج 1" is what the client's own screen says, and the marker that
# keeps a violation row from reading as a real record is carried by the site it belongs to
# and by the evidence card on the row.
DEMO_MARKER = "بيانات تجريبية"
SITE_MARKER_SUFFIX = f" ({DEMO_MARKER})"
LOCATION_MARKER_SUFFIX = f" · {DEMO_MARKER}"
EVIDENCE_PREFIX = "demo_"

SITE_TIMEZONE = ZoneInfo("Africa/Cairo")
# Eight Cairo days, so the dashboard's seven UTC buckets are all full. Seven days of rows would
# leave the oldest UTC bucket empty for the two hours after Cairo midnight, which is exactly
# when a late evening demonstration runs.
HISTORY_DAYS = 8

# How many violations a shift carries, before the day is cut off at the anchor. A night shift
# with a full crew and one supervisor is quiet; the packing gate in the morning is not.
SHIFT_COUNTS: dict[str, tuple[int, int]] = {
    "night": (1, 3),
    "morning": (4, 9),
    "evening": (3, 7),
}

# How often a violation is closed, by how long ago it happened. Today's are mostly open, which
# is what the dashboard's "needs follow-up" card counts.
RESOLVED_CHANCE: dict[int, float] = {0: 0.15, 1: 0.45, 2: 0.65}

# Rule mix: a missing hardhat is the everyday event on an Egyptian factory floor; goggles
# matter on the extrusion line only.
RULE_WEIGHTS: dict[str, float] = {"helmet": 0.45, "vest": 0.32, "gloves": 0.14, "goggles": 0.09}

# Cameras are not equally busy. Index refers to DEMO_CAMERAS below.
CAMERA_WEIGHTS = (0.34, 0.22, 0.28, 0.16)

# The extrusion camera was knocked two and a half days ago and nobody confirmed the new angle,
# so the product stopped counting on it: no violation may be dated after this, and the camera
# carries the stale-zones mark the console shows. A suspension in the health feed beside fresh
# violations on the same camera is a contradiction a client can see.
VIEW_CHANGED_OFFSET = timedelta(days=2, hours=6)
SUSPENDED_CAMERA = 1
# The camera whose stream drops in the current shift. Kept next to the suspension so a
# violation can never be dated inside an outage the health feed declares.
OUTAGE_CAMERA = 0
OLDER_OUTAGE_CAMERA = 3
# The tracker's own stale threshold: the silence a stream_lost event reports at the moment it
# fires, before anybody knows how long the outage will last.
OUTAGE_FIRE_SECONDS = 15.0

# One violation in this many has no evidence image, so the report's "(بلا صورة)" line is
# exercised instead of being a code path nobody has ever seen.
NO_EVIDENCE_CHANCE = 0.03
# One in this many has no work zone recorded, which the report calls out separately.
NO_ZONE_CHANCE = 0.04


@dataclass(frozen=True)
class DemoSite:
    name: str
    kind: str
    location: str


@dataclass(frozen=True)
class DemoZone:
    name: str
    kind: str
    polygon: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class DemoCamera:
    name: str
    site_index: int
    source_uri: str
    rules: tuple[str, ...]
    zones: tuple[DemoZone, ...]

    @property
    def work_zone_names(self) -> tuple[str, ...]:
        return tuple(zone.name for zone in self.zones if zone.kind == "work")


@dataclass(frozen=True)
class PlannedViolation:
    camera_index: int
    zone: str | None
    rule: str
    confidence: float
    occurred_at: datetime  # naive UTC, the way the database stores it
    resolved_at: datetime | None
    evidence: bool


@dataclass(frozen=True)
class PlannedHealthEvent:
    camera_index: int
    kind: str
    severity: str
    message: str
    details: dict
    created_at: datetime  # naive UTC
    acknowledged: bool


@dataclass(frozen=True)
class DemoAccount:
    """A login the demo ships with, so a fresh installation is walkable without hand edits.

    ``zone_from_camera`` names a camera whose first work zone becomes the account's zone. The
    name must be a real zone on that site: an account confined to a zone that does not exist
    passes "has a zone" and still sees nothing, which is the failure that made two violations
    invisible tonight.
    """

    username: str
    role: str
    site_index: int | None = None
    zone_from_camera: int | None = None
    portfolio: str | None = None
    # Days from the seed's anchor until a contractor's access ends. The catalogue requires an
    # end date on those roles, and a demo account without one is a role that cannot be created.
    access_days: int | None = None


@dataclass(frozen=True)
class DemoPlan:
    anchor: datetime  # naive UTC
    sites: tuple[DemoSite, ...]
    cameras: tuple[DemoCamera, ...]
    violations: tuple[PlannedViolation, ...]
    health_events: tuple[PlannedHealthEvent, ...]

    @property
    def site_names(self) -> tuple[str, ...]:
        return tuple(site.name for site in self.sites)

    @property
    def suspended_camera_index(self) -> int | None:
        """The camera whose counting stopped, and when, so the seed can mark it stale."""
        for event in self.health_events:
            if event.kind == "view_changed":
                return event.camera_index
        return None

    def suspension_time(self) -> datetime | None:
        for event in self.health_events:
            if event.kind == "view_changed":
                return event.created_at
        return None

    @property
    def open_violations(self) -> int:
        return sum(1 for row in self.violations if row.resolved_at is None)

    @property
    def with_evidence(self) -> int:
        return sum(1 for row in self.violations if row.evidence)

    def digest(self) -> str:
        """A hash of the whole dataset, so a reviewer can compare two runs by one value."""
        return hashlib.sha256(
            json.dumps(_plan_payload(self), ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()


def _plan_payload(plan: DemoPlan) -> dict:
    def iso(value: datetime | None) -> str | None:
        return None if value is None else value.isoformat()

    return {
        "version": DEMO_SEED_VERSION,
        "anchor": iso(plan.anchor),
        "sites": [
            {"name": site.name, "kind": site.kind, "location": site.location} for site in plan.sites
        ],
        "cameras": [
            {
                "name": camera.name,
                "site_index": camera.site_index,
                "source_uri": camera.source_uri,
                "rules": list(camera.rules),
                "zones": [
                    {
                        "name": zone.name,
                        "kind": zone.kind,
                        "polygon": [list(p) for p in zone.polygon],
                    }
                    for zone in camera.zones
                ],
            }
            for camera in plan.cameras
        ],
        "violations": [
            {
                "camera_index": row.camera_index,
                "zone": row.zone,
                "rule": row.rule,
                "confidence": row.confidence,
                "occurred_at": iso(row.occurred_at),
                "resolved_at": iso(row.resolved_at),
                "evidence": row.evidence,
            }
            for row in plan.violations
        ],
        "health_events": [
            {
                "camera_index": event.camera_index,
                "kind": event.kind,
                "severity": event.severity,
                "message": event.message,
                "details": event.details,
                "created_at": iso(event.created_at),
                "acknowledged": event.acknowledged,
            }
            for event in plan.health_events
        ],
    }


# ----------------------------------------------------------------------
# The tenant
# ----------------------------------------------------------------------

# The tenant. An Egyptian plastics converter in 10th of Ramadan with a finished-goods store
# in Borg El Arab, named, addressed and registered the way an Egyptian HSE manager's own
# installation is: the factory carries the commercial registry of its governorate and the
# tax card of the company, the store carries its branch registration, and the numbers are
# written in the forms those documents use.
#
# Every identifier below is invented. None of them belongs to a real firm, and every line
# that carries one also carries the demo marker, so a client reading his own screens never
# mistakes a sample registration for a live one. The formats are the real ones: a tax card
# number is nine digits, a commercial registry number is six digits quoted with the office
# that issued it, and Egyptian landlines and mobiles use the governorate code and the
# 010/011/012/015 prefixes.
DEMO_COMPANY = "مصنع الرواد للبلاستيك والنايلون"
DEMO_TENANT: dict[str, str] = {
    "company": DEMO_COMPANY,
    "tax_registration": "531-908-247",
    "commercial_registry_factory": "س.ت الشرقية 451287",
    "commercial_registry_store": "س.ت الإسكندرية 214773 (فرع)",
    "landline_factory": "055-234-5678",
    "landline_store": "03-456-7890",
    "mobile": "010-1234-5678",
}

DEMO_SITES: tuple[DemoSite, ...] = (
    DemoSite(
        name=f"{DEMO_COMPANY} — العاشر من رمضان{SITE_MARKER_SUFFIX}",
        kind="factory",
        location=(
            "المنطقة الصناعية B1 — قطعة 47، العاشر من رمضان، الشرقية · "
            f"{DEMO_TENANT['commercial_registry_factory']} · "
            f"ب.ض {DEMO_TENANT['tax_registration']} · "
            f"ت {DEMO_TENANT['landline_factory']}{LOCATION_MARKER_SUFFIX}"
        ),
    ),
    DemoSite(
        name=f"مخزن الرواد — برج العرب{SITE_MARKER_SUFFIX}",
        kind="warehouse",
        location=(
            "المنطقة الصناعية الثانية — قطعة 118، برج العرب، الإسكندرية · "
            f"{DEMO_TENANT['commercial_registry_store']} · "
            f"ت {DEMO_TENANT['landline_store']}{LOCATION_MARKER_SUFFIX}"
        ),
    ),
)

# The areas a plant names, not the areas a diagram names: a production hall, the extrusion
# line inside it, the loading bay, and the store gate. The pedestrian walkway is an ignore
# zone because that is what it is on the floor.
#
# Each name starts with an asset tag, the way a plant numbers its cameras, and the tag says
# demo. It is not decoration: the dashboard and the violations table show a camera name and a
# zone and nothing else, and those two screens are the ones that get photographed. A marker
# that lives only on the site name is invisible on both of them.
DEMO_CAMERAS: tuple[DemoCamera, ...] = (
    DemoCamera(
        name="DEMO-01 · صالة الإنتاج 1 — خط التعبئة",
        site_index=0,
        source_uri="rtsp://192.168.10.20:554/Streaming/Channels/101",
        rules=("helmet", "vest"),
        zones=(
            DemoZone(
                name="خط التعبئة",
                kind="work",
                polygon=((0.10, 0.35), (0.62, 0.34), (0.66, 0.95), (0.06, 0.95)),
            ),
        ),
    ),
    DemoCamera(
        name="DEMO-02 · خط البثق 2",
        site_index=0,
        source_uri="rtsp://192.168.10.21:554/Streaming/Channels/101",
        rules=("helmet", "vest", "goggles"),
        zones=(
            DemoZone(
                name="منصة البثق",
                kind="work",
                polygon=((0.18, 0.40), (0.55, 0.38), (0.60, 0.92), (0.14, 0.94)),
            ),
            DemoZone(
                name="ممر المشاة",
                kind="ignore",
                polygon=((0.63, 0.30), (0.95, 0.30), (0.95, 0.95), (0.64, 0.95)),
            ),
        ),
    ),
    DemoCamera(
        name="DEMO-03 · ساحة التحميل",
        site_index=0,
        source_uri="rtsp://192.168.10.22:554/Streaming/Channels/101",
        rules=("helmet", "vest", "gloves"),
        zones=(
            DemoZone(
                name="رصيف التحميل",
                kind="work",
                polygon=((0.05, 0.30), (0.55, 0.28), (0.58, 0.90), (0.03, 0.92)),
            ),
        ),
    ),
    DemoCamera(
        name="DEMO-04 · بوابة المخزن",
        site_index=1,
        source_uri="rtsp://192.168.20.15:554/Streaming/Channels/101",
        rules=("helmet", "vest"),
        zones=(
            DemoZone(
                name="منطقة الاستلام",
                kind="work",
                polygon=((0.20, 0.42), (0.80, 0.42), (0.84, 0.96), (0.16, 0.96)),
            ),
        ),
    ),
)

DEMO_SITE_NAMES: tuple[str, ...] = tuple(site.name for site in DEMO_SITES)
DEMO_CAMERA_NAMES: tuple[str, ...] = tuple(camera.name for camera in DEMO_CAMERAS)

# The logins a fresh installation ships with, one for every role in the catalogue, so the demo
# is the installation we demonstrate rather than a subset somebody completes by hand. Where a
# role needs a scope it cannot invent - a zone, a portfolio, a contract end date - the seed
# derives it from its own sites and cameras, so the account can do what its role is for.
#
# The portfolio is the one piece of shape the seed has to add for itself: two sites under one
# key is what makes a portfolio owner's screen different from a site administrator's, and a
# portfolio of one site proves nothing.
DEMO_PORTFOLIO = "محفظة الرواد الصناعية"

DEMO_ACCOUNTS: tuple[DemoAccount, ...] = (
    DemoAccount(username="demo-platform_admin", role="platform_admin"),
    DemoAccount(username="demo-site_admin", role="site_admin", site_index=0),
    DemoAccount(username="demo-hse_manager", role="hse_manager", site_index=0),
    # The zone-confined accounts take their zone from a camera that really has one.
    DemoAccount(
        username="demo-hse_officer",
        role="hse_officer",
        site_index=0,
        zone_from_camera=0,
    ),
    DemoAccount(
        username="demo-site_supervisor",
        role="site_supervisor",
        site_index=0,
        zone_from_camera=0,
    ),
    DemoAccount(username="demo-viewer", role="viewer", site_index=0),
    DemoAccount(username="demo-auditor", role="auditor", site_index=0),
    # Both sites carry this portfolio key, so this account reads two plants and the site
    # administrator above reads one.
    DemoAccount(
        username="demo-portfolio_owner",
        role="portfolio_owner",
        portfolio=DEMO_PORTFOLIO,
    ),
    DemoAccount(
        username="demo-contractor_admin",
        role="contractor_admin",
        site_index=0,
        zone_from_camera=0,
        access_days=90,
    ),
    DemoAccount(
        username="demo-contractor_user",
        role="contractor_user",
        site_index=0,
        zone_from_camera=0,
        access_days=30,
    ),
    DemoAccount(username="demo-service_account", role="service_account", site_index=0),
    # The second plant, so the portfolio owner has something the site-scoped accounts cannot see.
    DemoAccount(username="demo-viewer-site2", role="viewer", site_index=1),
)


def account_zone(account: DemoAccount) -> str | None:
    """The zone this account is confined to, or None.

    Read from the plan's own cameras so the name is a zone that exists. A zone-confined
    account pointed at a name no camera carries is the bug that made two violations invisible
    tonight: it passes every "has a zone" check and sees an empty screen.
    """
    if account.zone_from_camera is None:
        return None
    camera = DEMO_CAMERAS[account.zone_from_camera]
    if account.site_index is not None and camera.site_index != account.site_index:
        raise ValueError(
            f"{account.username}: zone comes from a camera on site {camera.site_index}, "
            f"but the account is scoped to site {account.site_index}"
        )
    for zone in camera.zones:
        if zone.kind == "work":
            return zone.name
    raise ValueError(f"{account.username}: camera {camera.name} has no work zone to scope to")


# ----------------------------------------------------------------------
# Time
# ----------------------------------------------------------------------


def to_naive_utc(moment: datetime) -> datetime:
    """The database stores naive UTC; an aware value is converted, a naive one is taken as UTC."""
    if moment.tzinfo is None:
        return moment.replace(microsecond=0)
    return moment.astimezone(UTC).replace(tzinfo=None, microsecond=0)


def default_anchor() -> datetime:
    """Now, to the minute: the demo's screens are windows on the last 24 hours."""
    return to_naive_utc(datetime.now(UTC))


def _shift_windows_utc(day: date) -> list[tuple[str, datetime, datetime]]:
    """The three shifts of one Cairo calendar day, as naive-UTC windows."""
    windows = []
    for key in ("night", "morning", "evening"):
        start, end = shift_window(key, day)
        windows.append(
            (
                key,
                start.astimezone(UTC).replace(tzinfo=None),
                end.astimezone(UTC).replace(tzinfo=None),
            )
        )
    return windows


def current_shift(anchor: datetime) -> tuple[str, date]:
    """Which shift of which Cairo day the anchor falls in, so the runbook can name it."""
    local = to_naive_utc(anchor).replace(tzinfo=UTC).astimezone(SITE_TIMEZONE)
    for key, shift in SHIFTS.items():
        if shift.start_hour <= local.hour < shift.end_hour:
            return key, local.date()
    return "night", local.date()


# ----------------------------------------------------------------------
# Generation
# ----------------------------------------------------------------------


def _pick_rule(rng: random.Random, camera: DemoCamera) -> str:
    weights = [RULE_WEIGHTS.get(key, 0.05) for key in camera.rules]
    return rng.choices(list(camera.rules), weights=weights, k=1)[0]


def _negative_class(rule_key: str) -> str:
    from app.core.ppe import PPE_CLASSES

    return PPE_CLASSES[rule_key]["negative"]


def _excluded(camera_index: int, occurred_at: datetime, anchor: datetime) -> bool:
    """Two windows in which a camera cannot have recorded a violation, applied to every row.

    Not special cases for the rows that happen to land there: the generator is told which
    periods the health feed declares, and a row inside one of them is a contradiction a client
    can read off two screens. Sampling happened to miss them on most anchors and hit them on
    three of a hundred and twenty, which is the definition of a latent bug.
    """
    if camera_index == SUSPENDED_CAMERA and occurred_at > anchor - VIEW_CHANGED_OFFSET:
        return True
    return any(
        outage.camera_index == camera_index and outage.start <= occurred_at <= outage.end
        for outage in _declared_outages(anchor)
    )


def _generate_violations(rng: random.Random, anchor: datetime) -> list[PlannedViolation]:
    local_now = anchor.replace(tzinfo=UTC).astimezone(SITE_TIMEZONE)
    rows: list[PlannedViolation] = []
    for day_offset in range(HISTORY_DAYS):
        day = local_now.date() - timedelta(days=day_offset)
        for shift_key, start, end in _shift_windows_utc(day):
            lo = start
            hi = min(end, anchor)
            if hi <= lo:
                # A shift that has not started (or started this very minute) holds nothing:
                # a report that lists an event at 22:10 while it is 10:00 is a fabrication.
                continue
            span = max(1, int((hi - lo).total_seconds() // 60))
            low, high = SHIFT_COUNTS[shift_key]
            count = max(1, min(rng.randint(low, high), span))
            for minute in sorted(rng.sample(range(span), k=count)):
                occurred_at = lo + timedelta(minutes=minute)
                camera_index = rng.choices(range(len(DEMO_CAMERAS)), weights=CAMERA_WEIGHTS, k=1)[0]
                camera = DEMO_CAMERAS[camera_index]
                zone: str | None = rng.choice(camera.work_zone_names)
                if rng.random() < NO_ZONE_CHANCE:
                    zone = None
                resolved = rng.random() < RESOLVED_CHANCE.get(day_offset, 0.8)
                resolved_at = None
                if resolved:
                    closed = occurred_at + timedelta(minutes=rng.randint(20, 300))
                    resolved_at = min(closed, anchor)
                    if resolved_at <= occurred_at:
                        resolved_at = occurred_at + timedelta(minutes=5)
                if _excluded(camera_index, occurred_at, anchor):
                    continue
                rows.append(
                    PlannedViolation(
                        camera_index=camera_index,
                        zone=zone,
                        rule=_negative_class(_pick_rule(rng, camera)),
                        confidence=round(rng.uniform(0.62, 0.94), 2),
                        occurred_at=occurred_at,
                        resolved_at=resolved_at,
                        evidence=rng.random() >= NO_EVIDENCE_CHANCE,
                    )
                )
    rows.sort(key=lambda row: (row.occurred_at, row.camera_index))
    return rows


def _current_shift_window(anchor: datetime) -> tuple[str, datetime, datetime]:
    """The shift the anchor falls in, as a naive-UTC window."""
    key, day = current_shift(anchor)
    for candidate, start, end in _shift_windows_utc(day):
        if candidate == key:
            return key, start, end
    raise RuntimeError("the current shift is not in its own day's windows")


@dataclass(frozen=True)
class DeclaredOutage:
    """A stream outage the health feed declares, and the two naive-UTC bounds it covers."""

    camera_index: int
    start: datetime
    end: datetime


def _declared_outages(anchor: datetime) -> tuple[DeclaredOutage, ...]:
    """Every outage the seed declares, and the only place one is described.

    The health events are built from this list and the violation filter reads it, so a camera
    can never record a violation inside a silence the same dataset reports. There are two: the
    factory camera's, inside the shift the run started in, and an older ten-minute one on the
    store camera three days back. Deriving the exclusion from the events rather than from one
    helper is what keeps the second from being forgotten.
    """
    _key, shift_start, shift_end = _current_shift_window(anchor)
    latest = min(anchor, shift_end) - timedelta(minutes=2)
    current_end = max(shift_start + timedelta(minutes=1), latest)
    current_start = max(shift_start, current_end - timedelta(minutes=12))
    older_end = anchor - timedelta(days=3, hours=4, minutes=50)
    older_start = older_end - timedelta(minutes=5)
    return (
        DeclaredOutage(OUTAGE_CAMERA, current_start, current_end),
        DeclaredOutage(OLDER_OUTAGE_CAMERA, older_start, older_end),
    )


def _generate_health_events(anchor: datetime) -> list[PlannedHealthEvent]:
    """What the product is for: a camera that could not see, written down where it is read.

    The outage is placed inside the shift the anchor falls in, on the factory camera, so the
    report an operator opens first carries both violations and a camera that could not see.
    A note that lands in the previous shift, or on the store while the factory is selected,
    is a note nobody reads during a demonstration.
    """
    current, older = _declared_outages(anchor)
    outage = (current.end - current.start).total_seconds()
    # The lost event fires when the stream has been silent for the tracker's own threshold, so
    # it states that, not the length of the outage. The restore event is the one that knows how
    # long the outage lasted. A lost event announcing eleven minutes at the moment the silence
    # began is a sentence an inspector would stop at.
    silent = OUTAGE_FIRE_SECONDS

    events = [
        PlannedHealthEvent(
            camera_index=3,
            kind="low_resolution",
            severity="warning",
            message=(
                "دقة الفيديو الواصلة 640×360، وهي أقل من 960×540. استخدم البث الرئيسي من "
                "الـDVR: البث الفرعي يصغّر الشخص إلى نحو ثلث حجمه، وتقل معه نسبة كشف المخالفات."
            ),
            details={"width": 640, "height": 360},
            # A few minutes before the factory's outage, inside the same shift: two cameras
            # failing in the same minute reads as a system-wide event.
            created_at=min(current.start + timedelta(minutes=2), current.end),
            acknowledged=False,
        ),
        PlannedHealthEvent(
            camera_index=current.camera_index,
            kind="stream_lost",
            severity="critical",
            message=(
                f"لا يصل فيديو من الكاميرا منذ {format_duration(silent)}. المخالفات في هذه "
                "المنطقة لا تُرصد الآن، والصورة في الشاشة ليست حيّة."
            ),
            details={"silent_seconds": silent},
            created_at=current.start,
            acknowledged=True,
        ),
        PlannedHealthEvent(
            camera_index=current.camera_index,
            kind="stream_restored",
            severity="info",
            message=f"عاد بث الكاميرا بعد انقطاع {format_duration(outage)}.",
            details={"outage_seconds": outage},
            created_at=current.end,
            acknowledged=True,
        ),
        PlannedHealthEvent(
            camera_index=SUSPENDED_CAMERA,
            kind="view_changed",
            severity="warning",
            message=(
                "تغيّرت زاوية تصوير الكاميرا بشكل واضح، والمناطق المرسومة عليها لم تعد تصف "
                "المكان. أُوقف احتساب المخالفات على هذه الكاميرا حتى تُؤكَّد الزاوية من جديد."
            ),
            details={"changed_fraction": 0.47},
            created_at=anchor - VIEW_CHANGED_OFFSET,
            acknowledged=False,
        ),
        PlannedHealthEvent(
            camera_index=2,
            kind="clock_drift",
            severity="warning",
            message=(
                f"{format_drift(180.0)}. وقت كل مخالفة في التقرير يأتي من الخادم، فالتوقيت "
                "سيبدو مخالفًا لتوقيت الفيديو على الجهاز حتى تُضبط ساعته."
            ),
            details={"drift_seconds": 180.0},
            created_at=anchor - timedelta(days=1, hours=4),
            acknowledged=False,
        ),
        PlannedHealthEvent(
            camera_index=older.camera_index,
            kind="stream_lost",
            severity="critical",
            message=(
                f"لا يصل فيديو من الكاميرا منذ {format_duration(silent)}. المخالفات في هذه "
                "المنطقة لا تُرصد الآن، والصورة في الشاشة ليست حيّة."
            ),
            details={"silent_seconds": silent},
            created_at=older.start,
            acknowledged=True,
        ),
        PlannedHealthEvent(
            camera_index=older.camera_index,
            kind="stream_restored",
            severity="info",
            message=(
                f"عاد بث الكاميرا بعد انقطاع "
                f"{format_duration((older.end - older.start).total_seconds())}."
            ),
            details={"outage_seconds": (older.end - older.start).total_seconds()},
            created_at=older.end,
            acknowledged=True,
        ),
    ]
    events.sort(key=lambda event: event.created_at)
    return events


def _ensure_site_coverage(rows: list[PlannedViolation], anchor: datetime) -> list[PlannedViolation]:
    """Every site's report for every started shift of today holds at least one row.

    The report screen opens on the first site in its picker, which is alphabetical, so the
    store can be the default. A default report that is honestly empty is still the wrong thing
    to open a demonstration with, and a second site with no violations at all would make the
    site filter pointless.
    """
    local_day = anchor.replace(tzinfo=UTC).astimezone(SITE_TIMEZONE).date()
    added: list[PlannedViolation] = []
    for _shift_key, start, end in _shift_windows_utc(local_day):
        low, high = start, min(end, anchor)
        if high <= low:
            continue
        for site_index in range(len(DEMO_SITES)):
            cameras_here = [
                index
                for index, camera in enumerate(DEMO_CAMERAS)
                if camera.site_index == site_index
            ]
            covered = any(
                row.camera_index in cameras_here and low <= row.occurred_at < high
                for row in rows + added
            )
            if covered:
                continue
            moment = min(high - timedelta(minutes=1), low + timedelta(minutes=17))
            for camera_index in cameras_here:
                if _excluded(camera_index, moment, anchor):
                    continue
                camera = DEMO_CAMERAS[camera_index]
                added.append(
                    PlannedViolation(
                        camera_index=camera_index,
                        zone=camera.work_zone_names[0],
                        rule=_negative_class(camera.rules[0]),
                        confidence=0.71,
                        occurred_at=moment,
                        resolved_at=None,
                        evidence=True,
                    )
                )
                break
    return rows + added


def build_plan(anchor: datetime | None = None) -> DemoPlan:
    """The whole dataset for one anchor. Same anchor, same plan, byte for byte."""
    moment = to_naive_utc(anchor) if anchor is not None else default_anchor()
    rng = random.Random(DEMO_RNG_SEED)
    violations = sorted(
        _ensure_site_coverage(_generate_violations(rng, moment), moment),
        key=lambda row: (row.occurred_at, row.camera_index),
    )
    return DemoPlan(
        anchor=moment,
        sites=DEMO_SITES,
        cameras=DEMO_CAMERAS,
        violations=tuple(violations),
        health_events=tuple(_generate_health_events(moment)),
    )


__all__ = [
    "DEMO_COMPANY",
    "DEMO_TENANT",
    "DEMO_ACCOUNTS",
    "DEMO_CAMERAS",
    "DEMO_CAMERA_NAMES",
    "DEMO_MARKER",
    "DEMO_PORTFOLIO",
    "DEMO_RNG_SEED",
    "DEMO_SEED_VERSION",
    "DEMO_SITES",
    "DEMO_SITE_NAMES",
    "EVIDENCE_PREFIX",
    "LOCATION_MARKER_SUFFIX",
    "SITE_MARKER_SUFFIX",
    "DemoAccount",
    "DemoCamera",
    "DemoPlan",
    "DemoSite",
    "DemoZone",
    "account_zone",
    "DeclaredOutage",
    "PlannedHealthEvent",
    "PlannedViolation",
    "build_plan",
    "current_shift",
    "default_anchor",
    "to_naive_utc",
]
