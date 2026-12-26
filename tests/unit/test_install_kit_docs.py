"""The install kit's numbers are the code's numbers, or the kit is wrong.

Three documents tell an installer what the system can do: the placement rule (what a camera
has to deliver), the install sequence (which rules can fire), and the handover the
commissioning script writes. Each one restates a number that lives in code, and a document
that drifts from the code is worse than no document: somebody stands in front of a client
with it.

These tests read the documents and compare them with the modules that own the values.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from app.core.ppe import SHIPPED_MODEL_CLASSES, capability_report
from scripts import ppe_pixel_budget as budget

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
SYSTEMD = ROOT / "deploy" / "systemd"
DOCKERFILE = ROOT / "docker" / "Dockerfile"
PLACEMENT_EN = DOCS / "CAMERA_PLACEMENT.md"
PLACEMENT_AR = DOCS / "CAMERA_PLACEMENT_AR.md"
INSTALL_KIT = DOCS / "INSTALL_KIT_AR.md"
RUNBOOK = DOCS / "OPERATOR_RUNBOOK_AR.md"
DRY_RUN = DOCS / "install-kit" / "DRY_RUN.md"


def test_the_kit_files_exist():
    for path in (PLACEMENT_EN, PLACEMENT_AR, INSTALL_KIT, RUNBOOK, DRY_RUN):
        assert path.is_file(), f"{path} is missing from the kit"
        assert path.stat().st_size > 1500, f"{path} is too thin to be a page an installer uses"


def test_the_target_size_is_the_same_number_in_both_frames():
    """150 px at the model input is 40% of a 1080p frame, and the page says both."""
    scale = budget.letterbox_scale(1920, 1080)
    source_px = budget.TARGET_PX / scale
    assert round(source_px) == 450
    assert 0.40 <= source_px / 1080 <= 0.42

    text = PLACEMENT_EN.read_text(encoding="utf-8")
    assert "150 px" in text and "40% of the picture height" in text
    assert "450 px" in text
    arabic = PLACEMENT_AR.read_text(encoding="utf-8")
    assert "١٥٠ بكسل" in arabic and "٤٠٪" in arabic


def test_the_lens_table_matches_the_pixel_budget_script():
    """Every distance in the placement page is one the script produces."""
    rows = budget.table()
    text = PLACEMENT_EN.read_text(encoding="utf-8")
    for row in rows:
        target = f"{row['distance_target_m']:.1f} m"
        weak = f"{row['distance_weak_m']:.1f} m"
        assert target in text, f"{row['lens_mm']} mm target distance {target} missing from the page"
        assert weak in text, f"{row['lens_mm']} mm weak distance {weak} missing from the page"


def test_the_dead_rules_in_the_documents_are_the_ones_the_weights_produce():
    """Both checkpoints, because the kit has to state the one the site actually runs.

    The default checkpoint can raise every rule; the October fallback cannot raise three of
    them and cannot display two. A kit that prints only the fallback's list tells an installer
    on the default model that working rules are dead.
    """
    from app.core.ppe import PRODUCT_MODEL_CLASSES

    default = capability_report(PRODUCT_MODEL_CLASSES)
    fallback = capability_report(SHIPPED_MODEL_CLASSES)
    assert default["rules_that_cannot_alert"] == []
    assert fallback["rules_that_cannot_alert"] == ["gloves", "boots", "goggles"]
    assert fallback["rules_that_cannot_display"] == ["boots", "goggles"]

    kit = INSTALL_KIT.read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)\n```", kit, re.DOTALL)
    payloads = [json.loads(block) for block in blocks if "rules_that_cannot_alert" in block]
    assert payloads, "the install kit must carry the capability blocks an installer reads"
    assert any(
        payload["rules_that_cannot_alert"] == default["rules_that_cannot_alert"]
        and payload["missing_product_classes"] == default["missing_product_classes"]
        for payload in payloads
    ), "the kit must state what the default checkpoint can do"
    assert any(
        payload["rules_that_cannot_alert"] == fallback["rules_that_cannot_alert"]
        and payload["rules_that_cannot_display"] == fallback["rules_that_cannot_display"]
        and payload["missing_product_classes"] == fallback["missing_product_classes"]
        for payload in payloads
    ), "the kit must state what the October fallback cannot do"

    # The distinction has to be said in words as well, in both places an installer reads.
    for text in (kit, RUNBOOK.read_text(encoding="utf-8")):
        assert "قفازات" in text and "حذاء" in text and "نظارات" in text


def test_the_install_kit_names_files_that_exist():
    """A sequence that tells an installer to copy a unit that is not there is a call-out."""
    kit = INSTALL_KIT.read_text(encoding="utf-8")
    for referenced, path in (
        ("deploy/systemd/nexora-api.service", "deploy/systemd/nexora-api.service"),
        ("deploy/systemd/nexora-caddy.service", "deploy/systemd/nexora-caddy.service"),
        (
            "deploy/systemd/nexora-audit-checkpoint.service",
            "deploy/systemd/nexora-audit-checkpoint.service",
        ),
        (
            "deploy/systemd/nexora-audit-checkpoint.timer",
            "deploy/systemd/nexora-audit-checkpoint.timer",
        ),
        ("scripts/setup_onprem.py", "scripts/setup_onprem.py"),
        ("scripts.commission_site", "scripts/commission_site.py"),
    ):
        assert referenced in kit, f"the kit must name {referenced}"
        assert (DOCS.parent / path).is_file(), f"{path} does not exist"


def test_the_audit_checkpoint_timer_ships_with_the_unit_it_fires():
    """The anchor is inert unless something runs it, and nothing in the product ran it.

    An append-only trail cannot see its own tail: deleting the newest rows leaves a shorter
    trail that verifies from its own beginning. The checkpoint is the anchor outside the table,
    and these two files are the only thing in the installation that writes one on a schedule.
    A regression that removes the timer puts the operator back to a trail that always reads
    intact, which is worse than a visible failure.
    """
    service = (SYSTEMD / "nexora-audit-checkpoint.service").read_text(encoding="utf-8")
    timer = (SYSTEMD / "nexora-audit-checkpoint.timer").read_text(encoding="utf-8")

    # A timer that fires a unit nobody installed anchors nothing, and so does one that fires
    # only on a manual start.
    assert "Unit=nexora-audit-checkpoint.service" in timer
    assert "WantedBy=timers.target" in timer
    assert "OnCalendar=hourly" in timer
    # A host that was off over the fire time must catch up: the rows written in between are
    # exactly the ones a skipped window leaves unanchored.
    assert "Persistent=true" in timer

    assert "-m app.cli audit-checkpoint" in service
    assert "EnvironmentFile=/opt/nexora/.env" in service
    assert "WorkingDirectory=/opt/nexora" in service
    # Oneshot, because it writes one row and exits; and no Restart=, because a broken trail is
    # reported by the unit failing rather than retried in a loop until it looks fine.
    assert "Type=oneshot" in service
    assert "Restart=" not in service


def test_the_timer_installer_rewrites_the_site_root():
    """A unit that runs /opt/nexora on a site installed elsewhere fails at 03:00, unwatched."""
    script = ROOT / "scripts" / "install_audit_checkpoint_timer.sh"
    result = subprocess.run(
        ["bash", str(script), "--site-root", "/srv/nexora-test", "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "/srv/nexora-test/.venv/bin/python" in result.stdout
    assert "/srv/nexora-test/.env" in result.stdout
    assert "/opt/nexora" not in result.stdout, "a path was left pointing at the default install"


def test_no_shipped_unit_requires_a_service_the_host_may_not_have():
    """A hard Requires= on postgresql.service is a failure the product must not have.

    The app can run under systemd while PostgreSQL runs in a container - the shape the repository's
    own docker-compose.yml db service describes. That host has no postgresql.service, so a
    Requires= fails the whole transaction. For the checkpoint that means the timer stays installed
    and enabled while the anchor never runs; for the API it means the product does not start at
    all on an install shape the kit supports. Ordering after the unit where it exists, and letting
    the process fail and restart loudly where it does not, works in both shapes.
    """
    for name in ("nexora-api.service", "nexora-audit-checkpoint.service"):
        service = (SYSTEMD / name).read_text(encoding="utf-8")
        unit_section = service.split("[Unit]", 1)[1].split("\n[", 1)[0]
        # Comments explain the rule and must not be read as the rule.
        directives = "\n".join(
            line for line in unit_section.splitlines() if not line.strip().startswith("#")
        )
        assert "Requires=" not in directives, (
            f"{name} must not Require= a unit the host may not have; a host with a container "
            "database would not start it at all"
        )
        after = directives.split("After=", 1)[1].splitlines()[0]
        assert "postgresql.service" in after, (
            f"where the host does have postgresql.service, {name} still starts after it"
        )


def test_the_timer_installer_says_which_database_shape_the_host_is():
    """The installer knows whether the database is a host unit, a container, or neither."""
    script = (ROOT / "scripts" / "install_audit_checkpoint_timer.sh").read_text(encoding="utf-8")
    assert "list-unit-files postgresql.service" in script
    assert "PostgreSQL in a container" in script
    assert "neither postgresql.service" in script


def test_the_compose_stack_anchors_the_trail_without_a_host_timer():
    """The container install has no systemd: the anchor has to be part of the stack, and a failed
    anchor has to be visible there too."""
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "\n  checkpoint:\n" in compose, "the compose stack must ship the anchor as a service"
    service = compose.split("\n  checkpoint:\n", 1)[1].split("\n  db:\n", 1)[0]
    assert "python -m app.cli audit-checkpoint" in service
    # The row is written by the serving role, so DATABASE_URL is the app's URL; the migration URL
    # is passed because the CLI migrates first, and left empty on purpose so an older .env starts.
    assert "DATABASE_URL" in service and "MIGRATION_DATABASE_URL" in service
    # A failed anchor must not leave a container that reads as healthy: the loop exits non-zero
    # and the restart policy turns that into a visible restart instead of an Up container whose
    # anchor stopped advancing.
    assert "exit 1" in service, "a failed checkpoint must end the container, not the loop"
    assert "restart: unless-stopped" in service, "the retry is the restart policy"


def _paths_the_image_copies(dockerfile: Path) -> set[str]:
    """Which files a build of this Dockerfile leaves in the image, read from its COPY lines.

    Only the final stage matters: a COPY with --from takes its content out of a builder stage,
    and the kit never addresses those paths. Everything else is resolved against the build
    context, which is the repository root.
    """
    copied: set[str] = set()
    lines = dockerfile.read_text(encoding="utf-8").splitlines()
    # Only the final stage survives into the image; a builder stage's COPY lines describe files
    # that are thrown away with it.
    last_from = max(
        index for index, line in enumerate(lines) if line.strip().upper().startswith("FROM ")
    )
    for raw in lines[last_from:]:
        line = raw.strip()
        if not line.upper().startswith(("COPY ", "ADD ")):
            continue
        parts = [part for part in line.split()[1:] if not part.startswith("--")]
        if any(part.startswith("--from") for part in line.split()[1:]):
            continue
        if len(parts) < 2:
            continue
        for source in parts[:-1]:
            path = ROOT / source
            if not path.exists():
                continue
            if path.is_dir():
                copied.update(
                    str(item.relative_to(ROOT)) for item in path.rglob("*") if item.is_file()
                )
            else:
                copied.add(source)
    return copied


def _commands_the_kit_runs_inside_the_container(kit: str) -> list[str]:
    """Every `python ...` the kit tells an operator to run with `docker compose exec`."""
    targets: list[str] = []
    for line in kit.splitlines():
        if "docker compose exec" not in line:
            continue
        for module in re.findall(r"python -m ([A-Za-z_][\w.]*)", line):
            targets.append(module.replace(".", "/") + ".py")
        for path in re.findall(r"python (\S+\.py)", line):
            targets.append(path.lstrip("./") if path.startswith("./") else path)
    return targets


def test_every_command_the_kit_runs_inside_the_image_resolves_in_the_image():
    """A container command the image cannot run is a call-out with the operator's name on it.

    The kit's path B tells an operator to run `python -m scripts.commission_site` inside the app
    container, and the image copied app/, migrations/ and alembic.ini but not scripts/, so that
    command answered "No module named scripts". This test reads the COPY lines of the Dockerfile
    and the commands of the kit and fails when the two disagree - which is the check that would
    have caught it before an operator did.
    """
    kit = INSTALL_KIT.read_text(encoding="utf-8")
    image = _paths_the_image_copies(DOCKERFILE)
    targets = _commands_the_kit_runs_inside_the_container(kit)
    assert targets, "the kit no longer runs anything inside the container; check the parser"
    for target in targets:
        if target in image:
            continue
        # A package copied as a directory is importable through its __init__.py.
        assert f"{target.rsplit('.py', 1)[0]}/__init__.py" in image, (
            f"the kit runs {target} inside the container, but docker/Dockerfile does not copy it"
        )


def test_the_dry_run_record_does_not_claim_the_compose_path_was_executed():
    text = DRY_RUN.read_text(encoding="utf-8")
    assert "Described only" in text or "described only" in text
    assert "Docker" in text
    assert "local RTSP server" in text
    # The record must state the substitute honestly rather than implying a site camera.
    assert "not a site camera" in text
