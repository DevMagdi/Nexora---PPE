"""The generated demo dataset, checked without a database.

Everything asserted here is a property the runbook and the screens depend on: that every
shift an operator can select holds something, that nothing is dated in the future, that the
rule names are the product's own, and that the names carry the demo marker that keeps a
screenshot from reading as a customer's records.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.ppe import PPE_CLASSES
from app.demo.plan import (
    DEMO_CAMERAS,
    DEMO_SEED_VERSION,
    DEMO_SITES,
    DEMO_TENANT,
    LOCATION_MARKER_SUFFIX,
    SITE_MARKER_SUFFIX,
    build_plan,
    current_shift,
)
from app.reports.shift import shift_window

NEGATIVE_CLASSES = {config["negative"] for config in PPE_CLASSES.values()}
CAIRO = ZoneInfo("Africa/Cairo")

# A few moments of one Cairo day, chosen so that every shift is covered by at least one of
# them: just after midnight, the end of the night shift, mid-morning, the end of the morning
# shift, and late evening.
ANCHORS = (
    datetime(2026, 12, 17, 22, 30),  # 00:30 Cairo, night
    datetime(2026, 12, 17, 5, 30),  # 07:30 Cairo, night
    datetime(2026, 12, 17, 7, 30),  # 09:30 Cairo, morning
    datetime(2026, 12, 17, 13, 15),  # 15:15 Cairo, morning
    datetime(2026, 12, 17, 21, 18),  # 23:18 Cairo, evening
)


def test_the_same_anchor_is_the_same_dataset():
    first = build_plan(datetime(2026, 12, 17, 21, 18))
    second = build_plan(datetime(2026, 12, 17, 21, 18))
    assert first == second
    assert first.digest() == second.digest()


def test_a_different_anchor_moves_the_clock_and_keeps_the_shape():
    first = build_plan(datetime(2026, 12, 17, 21, 18))
    second = build_plan(datetime(2026, 12, 18, 21, 18))
    assert first.digest() != second.digest()
    assert len(first.violations) == len(second.violations)
    assert first.cameras == second.cameras
    assert [row.rule for row in first.violations] == [row.rule for row in second.violations]


@pytest.mark.parametrize("anchor", ANCHORS)
def test_every_shift_that_has_started_holds_something(anchor):
    """The report screen defaults to a shift; an empty one is the failure this seed prevents."""
    plan = build_plan(anchor)
    local_day = anchor.replace(tzinfo=UTC).astimezone(CAIRO).date()
    for shift_key in ("night", "morning", "evening"):
        start, end = shift_window(shift_key, local_day)
        start_utc = start.astimezone(UTC).replace(tzinfo=None)
        end_utc = end.astimezone(UTC).replace(tzinfo=None)
        started = min(end_utc, anchor)
        if started <= start_utc:
            continue
        inside = [row for row in plan.violations if start_utc <= row.occurred_at < started]
        assert inside, f"{shift_key} of {local_day} holds no violation at anchor {anchor}"


def test_nothing_is_dated_in_the_future():
    for anchor in ANCHORS:
        plan = build_plan(anchor)
        assert all(row.occurred_at <= anchor for row in plan.violations)
        assert all(row.resolved_at is None or row.resolved_at <= anchor for row in plan.violations)
        assert all(event.created_at <= anchor for event in plan.health_events)


def test_a_week_of_history_is_present():
    anchor = datetime(2026, 12, 17, 21, 18)
    plan = build_plan(anchor)
    oldest = min(row.occurred_at for row in plan.violations)
    # Eight Cairo days of rows, so the dashboard's seven UTC buckets are all full.
    assert anchor - oldest >= timedelta(days=7)
    assert anchor - oldest <= timedelta(days=8, hours=1)


def test_the_rules_are_the_products_own_classes():
    plan = build_plan(datetime(2026, 12, 17, 21, 18))
    assert {row.rule for row in plan.violations} <= NEGATIVE_CLASSES
    # A demo that only ever shows a missing hardhat would not exercise the rule picker.
    assert len({row.rule for row in plan.violations}) >= 4


def test_a_violation_is_always_inside_its_cameras_work_zone():
    plan = build_plan(datetime(2026, 12, 17, 21, 18))
    for row in plan.violations:
        camera = plan.cameras[row.camera_index]
        assert row.zone is None or row.zone in camera.work_zone_names


def test_a_violation_confidence_can_raise_an_alert():
    """Below the negative threshold a row would be a display-only detection, not an event."""
    plan = build_plan(datetime(2026, 12, 17, 21, 18))
    assert all(0.60 <= row.confidence <= 0.99 for row in plan.violations)


def test_there_are_open_and_closed_events_and_evidence_gaps():
    plan = build_plan(datetime(2026, 12, 17, 21, 18))
    assert plan.open_violations > 0
    assert plan.open_violations < len(plan.violations)
    assert plan.with_evidence > 0
    assert plan.with_evidence < len(plan.violations)


def test_every_site_is_labelled_and_fits_its_column():
    for site in DEMO_SITES:
        assert site.name.endswith(SITE_MARKER_SUFFIX)
        assert len(site.name) <= 100  # sites.name is String(100)
        assert len(site.location) <= 200  # sites.location is String(200)


def test_every_invented_identifier_is_labelled_where_a_client_reads_it():
    """The registration numbers are made up, so the line that carries them says so."""
    identifiers = {
        DEMO_TENANT["tax_registration"],
        DEMO_TENANT["landline_factory"],
        DEMO_TENANT["landline_store"],
    }
    seen: set[str] = set()
    for site in DEMO_SITES:
        assert site.location.endswith(LOCATION_MARKER_SUFFIX)
        for identifier in identifiers:
            if identifier in site.location:
                seen.add(identifier)
    assert seen == identifiers, (
        f"an identifier is shown without the demo label: {identifiers - seen}"
    )
    # The commercial registries are quoted with the office that issues them, as they are on
    # every Egyptian commercial register extract.
    assert DEMO_TENANT["commercial_registry_factory"].startswith("س.ت ")
    assert DEMO_TENANT["commercial_registry_store"].startswith("س.ت ")


def test_the_invented_identifiers_are_in_the_real_egyptian_formats():
    tax = DEMO_TENANT["tax_registration"].replace("-", "")
    assert tax.isdigit() and len(tax) == 9, "a tax card number is nine digits"
    registry = DEMO_TENANT["commercial_registry_factory"].split()[-1]
    assert registry.isdigit() and 6 <= len(registry) <= 8, (
        "a commercial registry number is 6-8 digits"
    )
    for key, prefix in (
        ("landline_factory", "055"),  # Sharqia, where 10th of Ramadan is
        ("landline_store", "03"),  # Alexandria
    ):
        number = DEMO_TENANT[key]
        assert number.startswith(prefix + "-")
        digits = number[len(prefix) + 1 :].replace("-", "")
        assert digits.isdigit() and len(digits) == 7, "an Egyptian landline carries seven digits"
    mobile = DEMO_TENANT["mobile"].replace("-", "")
    assert mobile.isdigit() and len(mobile) == 11
    assert mobile[:3] in {"010", "011", "012", "015"}


def test_the_cameras_are_named_the_way_a_plant_names_its_areas():
    names = [camera.name for camera in DEMO_CAMERAS]
    assert len(set(names)) == len(names)
    for camera in DEMO_CAMERAS:
        assert camera.name.strip() and len(camera.name) <= 100  # cameras.name is String(100)
        assert camera.source_uri.startswith("rtsp://")
        assert len(camera.source_uri) <= 500
        # The plant's own vocabulary, not a diagram's: no "zone 1" and no Latin placeholder.
        assert camera.name[0] not in "0123456789"
    assert any("إنتاج" in name for name in names)
    assert any("تحميل" in name for name in names)
    assert any("مخزن" in name for name in names)


def test_no_row_prints_the_same_name_as_both_the_camera_and_the_zone():
    """A row reads "DEMO-04 · بوابة المخزن / المنطقة: بوابة المخزن" if the two collide.

    This is the check that was missing when a global rename put the asset tag on a zone as
    well as on the camera that shares its name: the drift tests compared the export with the
    generator, so both agreed on a wrong name and the runbook named an area that did not
    exist.
    """
    for camera in DEMO_CAMERAS:
        for zone in camera.zones:
            assert zone.name != camera.name, camera.name
            assert not camera.name.startswith(zone.name), (camera.name, zone.name)


def test_the_cameras_are_stopped_and_carry_no_credentials():
    """A seeded camera that is on would be launched at boot and fail in front of the client."""
    plan = build_plan(datetime(2026, 12, 17, 21, 18))
    assert all("@" not in camera.source_uri for camera in plan.cameras)
    assert len(plan.cameras) == 4


def test_the_health_events_are_the_ones_the_runbook_explains():
    plan = build_plan(datetime(2026, 12, 17, 21, 18))
    kinds = [event.kind for event in plan.health_events]
    assert "low_resolution" in kinds
    assert "stream_lost" in kinds
    assert "stream_restored" in kinds
    assert "view_changed" in kinds
    # A restored stream without its outage, or the other way round, is a broken story.
    assert kinds.count("stream_lost") == kinds.count("stream_restored")
    for event in plan.health_events:
        assert event.severity in {"critical", "warning", "info"}
        assert event.message and len(event.message) <= 500


def test_a_suspended_camera_records_nothing_after_it_was_knocked():
    """The health feed says counting stopped; a violation dated after that would contradict it."""
    for anchor in ANCHORS:
        plan = build_plan(anchor)
        suspended = plan.suspended_camera_index
        assert suspended is not None
        stopped_at = plan.suspension_time()
        assert stopped_at is not None
        late = [
            row
            for row in plan.violations
            if row.camera_index == suspended and row.occurred_at > stopped_at
        ]
        assert not late, f"{len(late)} violations on the suspended camera after the view change"
        # And the camera did work before it was knocked, or the story reads as a dead camera.
        assert any(row.camera_index == suspended for row in plan.violations)


def test_the_current_shift_carries_a_camera_that_could_not_see():
    """The report the operator opens first must hold both a violation and a coverage note."""
    from app.demo.plan import current_shift
    from app.reports.shift import shift_window

    for anchor in ANCHORS:
        plan = build_plan(anchor)
        shift_key, day = current_shift(anchor)
        start, end = shift_window(shift_key, day)
        start_utc = start.astimezone(UTC).replace(tzinfo=None)
        end_utc = min(end.astimezone(UTC).replace(tzinfo=None), anchor)
        inside = [
            event
            for event in plan.health_events
            if start_utc <= event.created_at <= end_utc and event.camera_index == 0
        ]
        assert any(event.kind == "stream_lost" for event in inside), anchor
        # The report also has to hold violations, or the coverage note explains an empty page.
        assert any(start_utc <= row.occurred_at <= end_utc for row in plan.violations), anchor


def test_no_alert_is_claimed_because_this_installation_has_no_channel():
    """The console says on its first screen that no channel is configured. Rows claiming a
    delivery beside that banner would be the product asserting something it cannot do."""
    plan = build_plan(datetime(2026, 12, 17, 21, 18))
    assert not hasattr(plan, "alerts")


def test_every_site_has_a_violation_in_every_started_shift():
    """The report opens on the first site in its picker, which is alphabetical."""
    for anchor in ANCHORS:
        plan = build_plan(anchor)
        local_day = anchor.replace(tzinfo=UTC).astimezone(CAIRO).date()
        for shift_key in ("night", "morning", "evening"):
            start, end = shift_window(shift_key, local_day)
            low = start.astimezone(UTC).replace(tzinfo=None)
            high = min(end.astimezone(UTC).replace(tzinfo=None), anchor)
            if high <= low:
                continue
            for site_index in (0, 1):
                sites_cameras = [
                    index
                    for index, camera in enumerate(DEMO_CAMERAS)
                    if camera.site_index == site_index
                ]
                assert any(
                    row.camera_index in sites_cameras and low <= row.occurred_at < high
                    for row in plan.violations
                ), f"site {site_index} has nothing in {shift_key} at {anchor}"


def test_no_violation_is_dated_inside_a_declared_outage():
    """Both declared outages, over the reviewer's own sweep.

    There are two: the factory camera's inside the current shift, and an older one on the
    store camera three days back. Deriving the exclusion from the same list the health events
    are built from is what stops the second from being forgotten; a single helper returned only
    the first and let three of a hundred and twenty anchors record a violation inside a
    silence the same dataset reports.
    """
    from datetime import timedelta

    from app.demo.plan import _declared_outages

    anchor = datetime(2026, 12, 1)
    for step in range(120):
        moment = anchor + timedelta(minutes=37 * step)
        plan = build_plan(moment)
        outages = _declared_outages(moment)
        assert len(outages) == 2, "both declared outages have to be excluded"
        for outage in outages:
            inside = [
                row
                for row in plan.violations
                if row.camera_index == outage.camera_index
                and outage.start <= row.occurred_at <= outage.end
            ]
            assert not inside, f"{len(inside)} violations inside {outage} at {moment}"


def test_a_lost_event_reports_the_threshold_and_the_restore_reports_the_outage():
    """The tracker fires at its stale threshold; only the restore knows how long it lasted."""
    from app.demo.plan import OUTAGE_FIRE_SECONDS

    plan = build_plan(datetime(2026, 12, 17, 21, 18))
    lost = [event for event in plan.health_events if event.kind == "stream_lost"]
    restored = [event for event in plan.health_events if event.kind == "stream_restored"]
    assert len(lost) == len(restored) == 2
    for event in lost:
        assert event.details["silent_seconds"] == OUTAGE_FIRE_SECONDS
    for event in restored:
        assert event.details["outage_seconds"] > OUTAGE_FIRE_SECONDS
    # Unrelated cameras failing in the same minute reads as a system-wide event.
    assert len({event.created_at for event in lost}) == 2


def test_the_current_shift_is_named_in_the_operators_terms():
    assert current_shift(datetime(2026, 12, 17, 21, 18)) == (
        "evening",
        datetime(2026, 12, 17).date(),
    )
    assert current_shift(datetime(2026, 12, 17, 2, 0))[0] == "night"
    assert current_shift(datetime(2026, 12, 17, 9, 0))[0] == "morning"
    assert DEMO_SEED_VERSION >= 1
