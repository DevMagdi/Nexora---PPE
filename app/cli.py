from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import secrets
import sys
from datetime import UTC, datetime

from sqlalchemy import func, select

from app.alerts.channels import warn_if_no_channel
from app.core.auth import hash_password
from app.core.password_policy import generate_password, validate_password
from app.core.roles import ROLES, SERVICE_ACCOUNT, normalise_role, permission_table, requires_site
from app.db.audit import add_audit_event
from app.db.models import ServiceAccountToken, Site, User
from app.db.session import AsyncSessionLocal

_USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,100}$")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description=(
            "On-prem industrial Mantik account provisioning, and the demo dataset that a "
            "sales demonstration runs on."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser(
        "create-user", help="Issue a local user account with a one-time password"
    )
    create.add_argument("--username", required=True)
    # The catalogue owns the list. A literal here is how this command came to offer three of
    # the six roles the server and the API already had, so an HSE officer could not be
    # provisioned on an installation that supports one.
    create.add_argument("--role", choices=ROLES, default="viewer")
    # A role the catalogue confines to a site cannot be issued without one: a contractor with
    # no site sees every plant, which is the opposite of the point.
    create.add_argument("--site-id", type=int, default=None)

    reset = commands.add_parser(
        "reset-password", help="Reset a user's password and revoke existing sessions"
    )
    reset.add_argument("--username", required=True)

    disable = commands.add_parser(
        "disable-user", help="Disable a user and revoke existing sessions"
    )
    disable.add_argument("--username", required=True)

    commands.add_parser("list-users", help="List usernames, roles, and account status")
    commands.add_parser(
        "audit-checkpoint",
        help="Anchor the verified audit trail's length and last seal",
    )

    issue = commands.add_parser(
        "issue-token", help="Mint a token for a service account, shown once"
    )
    issue.add_argument("--username", required=True)
    issue.add_argument("--label", required=True)
    issue.add_argument(
        "--capability",
        action="append",
        required=True,
        help="Repeat for each capability the token may use (see the API's /meta/permissions)",
    )
    issue.add_argument(
        "--expires-at",
        default=None,
        help="Optional ISO timestamp such as 2027-01-01T00:00:00; omit for no expiry",
    )


    # Demo data for a sales demonstration. Two commands, because a demo that cannot be taken
    # away again is a demo nobody dares to give.
    seed = commands.add_parser(
        "seed-demo",
        help="Write the demo dataset: a labelled Egyptian factory with a week of events",
    )
    seed.add_argument(
        "--anchor",
        default=None,
        help=(
            "The demo's clock as YYYY-MM-DDTHH:MM:SS in UTC. Default is now, so the screens are "
            "never empty; pass it to make two runs byte-identical."
        ),
    )
    seed.add_argument(
        "--allow-production",
        action="store_true",
        help="Permit the seed on APP_ENV=prod. Only for a host that is labelled as a demo.",
    )
    commands.add_parser("demo-purge", help="Remove every demo row and evidence card")
    return parser


async def _prepare_database() -> None:
    from app.main import upgrade_database

    await upgrade_database()


async def _create_user(username: str, role: str, site_id: int | None = None) -> tuple[int, str]:
    username = username.strip().casefold()
    if role not in ROLES:
        raise ValueError(f"Role must be one of: {', '.join(ROLES)}")
    if requires_site(role) and site_id is None:
        raise ValueError(f"A {role} account must be confined to one site; pass --site-id")
    if not _USERNAME_RE.fullmatch(username):
        raise ValueError(
            "Username must be 3-100 characters: lowercase letters, numbers, '.', '_' or '-'"
        )

    password = generate_password()
    validate_password(password, username)
    async with AsyncSessionLocal() as db:
        existing = await db.execute(select(User.id).where(func.lower(User.username) == username))
        if existing.scalar_one_or_none() is not None:
            raise ValueError("Username already exists")
        if site_id is not None and await db.get(Site, site_id) is None:
            raise ValueError(f"Site {site_id} not found")
        user = User(
            username=username,
            password_hash=hash_password(password),
            role=role,
            site_id=site_id,
            is_active=True,
            must_change_password=True,
        )
        db.add(user)
        await db.flush()
        await add_audit_event(
            db,
            "user.created_from_cli",
            target_type="user",
            target_id=user.id,
            details={"role": role},
        )
        await db.commit()
        return user.id, password


async def _reset_password(username: str) -> str:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(User)
            .where(func.lower(User.username) == username.strip().casefold())
            .with_for_update()
        )
        user = result.scalar_one_or_none()
        if user is None:
            raise ValueError("User not found")
        password = generate_password()
        validate_password(password, user.username)
        user.password_hash = hash_password(password)
        user.must_change_password = True
        user.token_version += 1
        user.failed_login_attempts = 0
        user.last_failed_login_at = None
        user.locked_until = None
        await add_audit_event(
            db,
            "user.password_reset_from_cli",
            target_type="user",
            target_id=user.id,
        )
        await db.commit()
        return password


async def _disable_user(username: str) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(User)
            .where(func.lower(User.username) == username.strip().casefold())
            .with_for_update()
        )
        user = result.scalar_one_or_none()
        if user is None:
            raise ValueError("User not found")
        from app.core.roles import LEGACY_ROLE_ALIASES, PLATFORM_ADMIN

        # The last administrator is protected by what the role means, not by the string it was
        # written with: after the catalogue widened, an installation whose admins are stored as
        # platform_admin would otherwise lose its only one without a word.
        admin_names = (PLATFORM_ADMIN,) + tuple(
            old for old, new_role in LEGACY_ROLE_ALIASES.items() if new_role == PLATFORM_ADMIN
        )
        if user.role in admin_names and user.is_active:
            active_admins = await db.execute(
                select(func.count(User.id)).where(
                    User.role.in_(admin_names),
                    User.is_active.is_(True),
                    User.id != user.id,
                )
            )
            if active_admins.scalar_one() < 1:
                raise ValueError(
                    "Cannot disable the last active administrator for this installation"
                )
        user.is_active = False
        user.token_version += 1
        await add_audit_event(
            db,
            "user.disabled_from_cli",
            target_type="user",
            target_id=user.id,
        )
        await db.commit()


async def _issue_token(
    username: str, label: str, capabilities: list[str], expires_at: str | None
) -> tuple[int, str]:
    """Mint a service-account token and return it once, with the row id.

    The verification path existed with nothing to create its row. This is that missing half,
    matching the other provisioning commands: the account must already be a service account,
    every capability must be one the catalogue publishes, and only the hash is stored.
    """
    wanted = sorted(set(capabilities))
    known = set(permission_table()["capabilities"])
    unknown = sorted(set(wanted) - known)
    if unknown:
        raise ValueError(f"Unknown capability: {', '.join(unknown)}")
    moment = None
    if expires_at is not None:
        try:
            moment = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"--expires-at must be an ISO timestamp, got {expires_at!r}") from exc
        if moment.tzinfo is not None:
            moment = moment.astimezone(UTC).replace(tzinfo=None)
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(User)
            .where(func.lower(User.username) == username.strip().casefold())
            .with_for_update()
        )
        user = result.scalar_one_or_none()
        if user is None or normalise_role(user.role) != SERVICE_ACCOUNT:
            raise ValueError("Service account not found")
        if not user.is_active:
            raise ValueError("Service account is disabled")
        raw = secrets.token_urlsafe(32)
        row = ServiceAccountToken(
            user_id=user.id,
            label=label.strip(),
            token_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            capabilities=json.dumps(wanted),
            expires_at=moment,
        )
        db.add(row)
        await db.flush()
        await add_audit_event(
            db,
            "service_token.issued_from_cli",
            target_type="user",
            target_id=user.id,
            details={"label": row.label, "capabilities": wanted},
            site_id=user.site_id,
        )
        await db.commit()
        return row.id, raw


async def _list_users() -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).order_by(User.id))
        for user in result.scalars().all():
            print(
                f"id={user.id}\tusername={user.username}\trole={user.role}"
                f"\tactive={user.is_active}"
                f"\tmust_change_password={user.must_change_password}"
            )


def _parse_anchor(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            f"--anchor must be an ISO timestamp such as 2026-12-17T21:00:00, got {value!r}"
        ) from exc
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


async def _seed_demo(anchor: str | None, allow_production: bool) -> int:
    from app.demo import DemoSeedRefused, seed_demo

    try:
        result = await seed_demo(anchor=_parse_anchor(anchor), allow_production=allow_production)
    except DemoSeedRefused as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print("Demo seed applied. Everything below is DEMO DATA, not a customer's records.")
    print(f"  batch:      {result.batch}")
    print(f"  anchor:     {result.anchor.isoformat()}Z  (the demo clock)")
    print(f"  digest:     {result.digest}")
    print(f"  sites:      {result.sites}  {' | '.join(result.site_names)}")
    print(f"  cameras:    {result.cameras}  (all stopped; point one at a real stream to go live)")
    print(f"  zones:      {result.zones}")
    print(
        f"  violations: {result.violations} ({result.open_violations} open, "
        f"{result.evidence_files} with an evidence card)"
    )
    print(f"  health:     {result.health_events} camera-health events")
    print("  alerts:     none, and the console says why: no channel is configured here")
    print(f"  evidence:   {result.evidence_files} cards under the frames directory")
    if result.replaced:
        print(
            f"  replaced:   the previous demo batch ({result.removed_violations} violations "
            "removed first)"
        )
    from app.alerts.arabic import format_site_day

    print(
        "  report now: "
        f"{result.site_names[0]} · {result.day.isoformat()} "
        f"({format_site_day(result.day)}) · {result.shift_label}"
    )
    print("Next: open the dashboard and follow docs/DEMO_RUNBOOK_AR.md.")
    return 0


async def _demo_purge() -> int:
    from app.demo import purge_demo

    result = await purge_demo()
    if not result.sites and not result.violations:
        print("No demo data found; nothing to remove.")
        return 0
    print("Demo data removed.")
    print(f"  sites:      {result.sites}  {' | '.join(result.site_names)}")
    print(f"  cameras:    {result.cameras}")
    print(f"  violations: {result.violations}")
    print(f"  health:     {result.health_events}")
    print("  alerts:     none")
    print(f"  evidence:   {result.evidence_files} cards deleted")
    return 0


async def _run(args: argparse.Namespace) -> int:
    await _prepare_database()
    if args.command == "create-user":
        user_id, password = await _create_user(args.username, args.role, args.site_id)
        print(f"Issued user id: {user_id}")
        print(f"Username: {args.username.strip().casefold()}")
        print(f"Temporary password (displayed once): {password}")
        print(
            "The user must change this password at first sign-in. Deliver it through a private channel."
        )
        return 0
    if args.command == "reset-password":
        password = await _reset_password(args.username)
        print(f"Temporary password (displayed once): {password}")
        print(
            "All prior sessions have been revoked; the user must change this password at sign-in."
        )
        return 0
    if args.command == "disable-user":
        await _disable_user(args.username)
        print("User disabled; all prior sessions have been revoked.")
        return 0
    if args.command == "audit-checkpoint":
        """Anchor the trail's length and last seal.

        Exit codes, matching scripts/verify_audit_chain.py: 0 anchored, 2 could not checkpoint.
        A key that cannot be used is not tampering, and a monitoring check that reads exit 1 as
        "the trail is broken" must not be told the wrong thing by a missing environment
        variable. The decision about which key is usable stays where it already lives, in the
        audit writer; this only makes its failure legible.
        """
        from app.db.audit import write_audit_checkpoint

        try:
            async with AsyncSessionLocal() as db:
                row = await write_audit_checkpoint(db)
        except Exception as exc:
            print(f"could not checkpoint: {exc}", file=sys.stderr)
            return 2
        print(f"Audit checkpoint {row.id}: {row.row_count} sealed rows, last seal {row.last_hash}")
        return 0
    if args.command == "issue-token":
        token_id, raw = await _issue_token(
            args.username, args.label, args.capability, args.expires_at
        )
        print(f"Issued service token id: {token_id}")
        print(f"Token (displayed once): {raw}")
        print("Only its hash is stored. Deliver it through a private channel.")
        return 0
    if args.command == "seed-demo":
        return await _seed_demo(args.anchor, args.allow_production)
    if args.command == "demo-purge":
        return await _demo_purge()
    await _list_users()
    return 0


def main() -> int:
    # Every entry point enforces the alert-channel rule, not only the web server: this CLI
    # provisions accounts on a live installation that must be able to alert somebody.
    warn_if_no_channel("python -m app.cli")
    args = _parser().parse_args()
    try:
        return asyncio.run(_run(args))
    except (ValueError, RuntimeError) as exc:
        print(f"Provisioning failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
