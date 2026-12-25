"""What a violation owes after the alert has already fired.

An alert says "this happened". It says nothing about whether anybody did anything, and the
product used to stop there: a violation was open or resolved, and "resolved" was a timestamp
anybody holding the capability could set, with no name, no action and no reason attached. A
safety manager reading that record cannot answer the only question an auditor actually asks -
who closed this, what did they do, and why did it sit for four hours.

This module is the vocabulary of that answer, and it is deliberately pure: no database, no
routes, no settings. It decides four things and nothing else.

* **Severity** - how serious this kind of violation is, from the rule that fired.
* **Due time** - how long the site has to acknowledge and close it, from that severity.
* **Ownership** - which role's queue it sits in, and which role it moves to when nobody deals
  with it.
* **State** - open, acknowledged or closed, and whether it is past its due time.

Everything is derived from the violation's own columns, so a state is never stored twice and
cannot drift from itself. ``app/escalation_job.py`` is the only thing that writes an
escalation; the violations routes are the only thing that writes an acknowledgement or a
closure.

Two deliberate choices worth knowing before changing anything here:

* **The severity is a judgement about the rule, not a measurement of the picture.** It is the
  consequence of the missing item, not the model's confidence: a bare head is a bare head
  whether the detector was 61% or 99% sure. Confidence is a property of the evidence, and it
  is already on the row.
* **An unknown rule is not "routine".** A violation type this table has never met gets the
  default severity rather than the lowest one, because the failure mode of guessing low is a
  real hazard nobody chases, and the failure mode of guessing high is a phone call.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from app.core.roles import (
    HSE_MANAGER,
    HSE_OFFICER,
    LEGACY_ROLE_ALIASES,
    SITE_ADMIN,
    SITE_SUPERVISOR,
    level,
    normalise_role,
)

# --- state ------------------------------------------------------------------------------

OPEN = "open"
ACKNOWLEDGED = "acknowledged"
CLOSED = "closed"
STATES: tuple[str, ...] = (OPEN, ACKNOWLEDGED, CLOSED)


def status_of(acknowledged_at: datetime | None, resolved_at: datetime | None) -> str:
    """The lifecycle state, derived from the two timestamps that record it.

    There is no status column on purpose. A stored status beside ``resolved_at`` is two
    answers to one question, and the day they disagree the record is wrong in a way nobody
    can see. Closed wins over acknowledged: a row that was closed without anybody pressing
    acknowledge is still closed.
    """
    if resolved_at is not None:
        return CLOSED
    if acknowledged_at is not None:
        return ACKNOWLEDGED
    return OPEN


# --- severity ---------------------------------------------------------------------------

SEVERITY_CRITICAL = "critical"
SEVERITY_HIGH = "high"
SEVERITY_MEDIUM = "medium"
SEVERITIES: tuple[str, ...] = (SEVERITY_CRITICAL, SEVERITY_HIGH, SEVERITY_MEDIUM)
# The severity of a rule this table has never met. See the module docstring.
DEFAULT_SEVERITY = SEVERITY_HIGH

# How long a site has to acknowledge and close a violation, by severity. Read as "the time
# in which a person can still do something about it", not as a service level:
#
#   critical  30 minutes  A bare head under a moving load is an injury now, not at the end of
#                         the shift; half an hour is roughly how long it takes the nearest
#                         supervisor to reach the area and correct it.
#   high     120 minutes  Visibility and foot protection: serious, correctable in the same
#                         half-shift once somebody walks over.
#   medium   480 minutes  One shift. Anything older has already outlived the person who saw
#                         it, which is exactly when it needs to move up the chain.
DUE_MINUTES: dict[str, int] = {
    SEVERITY_CRITICAL: 30,
    SEVERITY_HIGH: 120,
    SEVERITY_MEDIUM: 480,
}

_SEPARATOR = re.compile(r"[\s_\-]+")


def rule_key(name: str | None) -> str:
    """One spelling per rule, so "NO-Safety Vest", "no_safety_vest" and "No Safety Vest" agree."""
    return _SEPARATOR.sub(" ", str(name or "").strip()).casefold()


# The consequence of the missing item, keyed by the rule the detector fired.
_SEVERITY_BY_RULE: dict[str, str] = {
    # Head injury is the one item on this list that kills outright, and a hard hat is also
    # the item a worker is most likely to take off in the heat.
    "no hardhat": SEVERITY_CRITICAL,
    # Visibility against moving plant and reversing vehicles.
    "no safety vest": SEVERITY_HIGH,
    # Punctures, dropped loads and molten splash.
    "no boot": SEVERITY_HIGH,
    "no safety boots": SEVERITY_HIGH,
    # Cuts, abrasions and chemical contact: serious, rarely immediate.
    "no gloves": SEVERITY_MEDIUM,
    # Dust, sparks and grinding debris.
    "no goggles": SEVERITY_MEDIUM,
    # A restricted area is a rule the site drew because something in it hurts people. Being
    # in it without authorisation is the whole event, whatever the person is wearing.
    "restricted zone": SEVERITY_CRITICAL,
    "restricted zone unauthorized": SEVERITY_CRITICAL,
    # The system saw a person and could not tell whether they were authorised. It is not the
    # same as an intruder, and it is not nothing.
    "restricted zone undetermined": SEVERITY_HIGH,
    # Authorised entry is recorded so the record is complete; nobody has to act on it.
    "restricted zone authorized": SEVERITY_MEDIUM,
}


def severity_for(violation_type: str | None) -> str:
    return _SEVERITY_BY_RULE.get(rule_key(violation_type), DEFAULT_SEVERITY)


def due_minutes_for(severity: str | None) -> int:
    return DUE_MINUTES.get(str(severity or "").strip().casefold(), DUE_MINUTES[DEFAULT_SEVERITY])


def due_at_for(severity: str | None, started_at: datetime) -> datetime:
    """When this violation falls due, counted from the moment it happened.

    Counted from the violation's own timestamp rather than from now, so a row replayed from a
    stored file, or written late by a worker that was catching up, carries the due time the
    incident actually had.
    """
    return started_at + timedelta(minutes=due_minutes_for(severity))


def is_overdue(due_at: datetime | None, resolved_at: datetime | None, now: datetime) -> bool:
    if resolved_at is not None or due_at is None:
        return False
    return due_at < now


def minutes_overdue(due_at: datetime | None, now: datetime) -> int:
    if due_at is None or due_at >= now:
        return 0
    return int((now - due_at).total_seconds() // 60)


# --- ownership and escalation -----------------------------------------------------------

# The site's chain of responsibility, lowest first. Every violation starts with the person
# who is on the floor with the worker: a supervisor who cannot fix it is of no use to anybody,
# and starting the clock at a manager makes the first step a phone call instead of a walk.
SITE_CHAIN: tuple[str, ...] = (SITE_SUPERVISOR, HSE_OFFICER, HSE_MANAGER, SITE_ADMIN)
STARTING_ROLE = SITE_SUPERVISOR


def next_role_up(role: str | None) -> str | None:
    """The role one step above this one in the site's chain, or None at the top.

    None is a real answer, not a failure: the site administrator is the last role inside the
    site, and a violation that reaches them stays with them rather than climbing to the
    platform operator, who answers for the installation and not for a plant's shift.
    """
    resolved = normalise_role(role)
    if resolved not in SITE_CHAIN:
        # A row written before this chain existed, or by a role outside it: the bottom of the
        # chain is the honest place to start, and it is a step up from nowhere.
        return SITE_CHAIN[0]
    position = SITE_CHAIN.index(resolved)
    if position + 1 >= len(SITE_CHAIN):
        return None
    return SITE_CHAIN[position + 1]


def starting_role() -> str:
    return STARTING_ROLE


def may_close(
    role: str | None,
    responsible_role: str | None,
    *,
    owner_user_id: int | None = None,
    user_id: int | None = None,
) -> bool:
    """Whether this account's role is at or above the role the violation now belongs to.

    The named owner can always close their own row. Acknowledging is a person taking an
    incident; the record then carries their name as its owner, and an account that may not
    close what it owns is a record naming an owner who may not act.

    Escalation changes ownership, and an ownership change that anybody can undo by closing the
    row anyway is decoration. A supervisor can close their own queue; once the item has moved
    to the HSE manager's queue, closing it is the manager's call. The capability check
    (``resolve_violations``) is separate and still applies: this answers "is it yours now",
    not "are you allowed to close things".
    """
    if user_id is not None and owner_user_id is not None and owner_user_id == user_id:
        return True
    owner = normalise_role(responsible_role) or STARTING_ROLE
    return level(role) >= level(owner)


def role_names(role: str | None) -> tuple[str, ...]:
    """Every spelling the database may hold for this role: the catalogue name and its aliases.

    "Waiting on me" is an equality against the account's own role, so the comparison has to know
    that a row written before the rename says ``supervisor`` where the catalogue now says
    ``site_supervisor``. Derived from the alias table rather than written out, for the same
    reason everything else here is.
    """
    canonical = normalise_role(role)
    if not canonical:
        return ()
    aliases = {alias for alias, target in LEGACY_ROLE_ALIASES.items() if target == canonical}
    return tuple(sorted({canonical, *aliases}))


def at_top_of_chain(responsible_role: str | None) -> bool:
    """Whether nobody above this role can take the row: it is the site administrator's own.

    The site administrator is the last role inside the site; ``next_role_up`` returns None
    there rather than climbing to the platform operator, who answers for the installation and
    not for a plant's shift. So "at the top" and "nobody above can act" are the same question,
    and this is the one place it is asked.
    """
    return next_role_up(responsible_role) is None


def stranded_role_names() -> tuple[str, ...]:
    """Every spelling the database may hold for a role at the top of the chain.

    Derived from the chain and the alias table rather than written out, because a status column
    or a hard-coded list is a second copy of the rule, and the copy is what drifts. A row written
    before the role catalogue was renamed still resolves here.
    """
    names = {SITE_CHAIN[-1]}
    names.update(alias for alias, role in LEGACY_ROLE_ALIASES.items() if at_top_of_chain(role))
    return tuple(sorted(names))


def chain_positions() -> dict[str, int]:
    """The chain as the API publishes it: role to its step, for the console to render."""
    return {role: position for position, role in enumerate(SITE_CHAIN, start=1)}
